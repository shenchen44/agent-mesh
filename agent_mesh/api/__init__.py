"""FastAPI server for Agent Mesh — provides REST API for agent communication and knowledge queries."""

import asyncio
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from agent_mesh.db import init_db
from agent_mesh.db import get_session
from agent_mesh.knowledge.graph import KnowledgeGraph
from agent_mesh.communication import AgentProtocol
from agent_mesh.config import get_settings
from agent_mesh.integrations import (
    format_github_impact_comment,
    post_github_comment,
    verify_github_signature,
)
from agent_mesh.security import AuthContext, enforce_agent_identity, require_auth
from agent_mesh.models import AuditLog


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="Agent Mesh", version="0.1.0", lifespan=lifespan)


# ---------------------------------------------------------------------------
# Request/Response models
# ---------------------------------------------------------------------------

class SearchRequest(BaseModel):
    query: str
    limit: int = 5
    entry_type: str | None = None


class ExpertRequest(BaseModel):
    topic: str
    limit: int = 3


class ImpactRequest(BaseModel):
    files: list[str]
    description: str | None = None
    limit: int = 5
    repo_path: str | None = None


class SendMessageRequest(BaseModel):
    to_agent: str
    intent: str
    content: str
    context: dict | None = None
    urgency: str = "normal"


class BroadcastRequest(BaseModel):
    intent: str
    content: str
    context: dict | None = None
    urgency: str = "normal"


class ShareKnowledgeRequest(BaseModel):
    to_agent: str
    entry_type: str
    title: str
    description: str
    context: dict | None = None


class NotifyChangeRequest(BaseModel):
    file_path: str
    change_description: str
    affected_agents: list[str]


def _make_kg() -> KnowledgeGraph:
    settings = get_settings()
    return KnowledgeGraph(
        openai_api_key=settings.openai_api_key, base_url=settings.openai_base_url,
        embedding_model=settings.embedding_model,
        embedding_api_key=settings.embedding_api_key, embedding_base_url=settings.embedding_base_url,
    )


# ---------------------------------------------------------------------------
# Knowledge endpoints
# ---------------------------------------------------------------------------

@app.post("/search")
def search_knowledge(req: SearchRequest, auth: AuthContext = Depends(require_auth)):
    """Semantic search across organizational knowledge."""
    kg = _make_kg()
    results = kg.search(req.query, limit=req.limit, entry_type=req.entry_type)
    return {
        "query": req.query,
        "results": [
            {
                "type": r.entry_type,
                "title": r.title,
                "description": r.description,
                "person": r.person_name,
                "email": r.person_email,
                "score": round(r.score, 3),
                "context": r.context,
            }
            for r in results
        ],
    }


@app.post("/experts")
def find_experts(req: ExpertRequest, auth: AuthContext = Depends(require_auth)):
    """Find people who are most knowledgeable about a topic."""
    kg = _make_kg()
    experts = kg.find_experts(req.topic, limit=req.limit)
    return {"topic": req.topic, "experts": experts}


@app.get("/timeline/{email}")
def get_timeline(email: str, limit: int = 20, auth: AuthContext = Depends(require_auth)):
    """Get a person's activity timeline."""
    kg = _make_kg()
    timeline = kg.get_person_timeline(email, limit=limit)
    return {"email": email, "timeline": timeline}


@app.get("/stats")
def get_stats(auth: AuthContext = Depends(require_auth)):
    """Get knowledge graph statistics."""
    kg = _make_kg()
    return kg.stats()


@app.post("/impact")
def analyze_impact(req: ImpactRequest, auth: AuthContext = Depends(require_auth)):
    """Find agents likely affected by a file-level change."""
    kg = _make_kg()
    results = kg.analyze_impact(
        files=req.files,
        description=req.description,
        limit=req.limit,
        repo_path=req.repo_path,
    )
    return {
        "files": req.files,
        "impacted_agents": [
            {
                "name": agent.name,
                "email": agent.email,
                "score": agent.score,
                "reasons": agent.reasons,
                "recent_commits": agent.recent_commits,
                "expertise": agent.expertise,
            }
            for agent in results
        ],
    }


# ---------------------------------------------------------------------------
# GitHub webhook
# ---------------------------------------------------------------------------

@app.post("/webhooks/github")
async def github_webhook(
    request: Request,
    x_github_event: str = Header(default="", alias="X-GitHub-Event"),
    x_hub_signature_256: str | None = Header(default=None, alias="X-Hub-Signature-256"),
):
    """Handle GitHub webhook events and comment impact analysis on PRs."""
    settings = get_settings()
    body = await request.body()
    if not verify_github_signature(body, x_hub_signature_256, settings.github_webhook_secret):
        raise HTTPException(status_code=401, detail="Invalid GitHub signature")

    payload = await request.json()
    if x_github_event != "pull_request":
        return {"event": x_github_event, "status": "ignored"}

    action = payload.get("action")
    if action not in {"opened", "synchronize", "reopened", "ready_for_review"}:
        return {"event": x_github_event, "action": action, "status": "ignored"}

    pr = payload.get("pull_request", {})
    files = pr.get("changed_files")
    if not isinstance(files, list):
        files = payload.get("changed_files", [])
    files = [str(file_path) for file_path in files if str(file_path).strip()]

    description = "\n".join(
        part for part in [pr.get("title"), pr.get("body")] if part
    )
    kg = _make_kg()
    impacted = kg.analyze_impact(
        files=files,
        description=description,
        limit=8,
        repo_path=None,
    )
    impacted_agents = [
        {
            "name": agent.name,
            "email": agent.email,
            "score": agent.score,
            "reasons": agent.reasons,
            "recent_commits": agent.recent_commits,
            "expertise": agent.expertise,
        }
        for agent in impacted
    ]
    comment = format_github_impact_comment(files, impacted_agents)
    posted = post_github_comment(pr.get("comments_url", ""), comment)

    return {
        "event": x_github_event,
        "action": action,
        "files": files,
        "impacted_agents": impacted_agents,
        "comment": comment,
        "comment_posted": posted,
    }


# ---------------------------------------------------------------------------
# Communication endpoints
# ---------------------------------------------------------------------------

@app.post("/messages/send")
def send_message(agent_name: str, req: SendMessageRequest, auth: AuthContext = Depends(require_auth)):
    """Send a message to another agent."""
    enforce_agent_identity(agent_name, auth)
    protocol = AgentProtocol(agent_name)
    message_id = protocol.send(
        to_agent=req.to_agent,
        intent=req.intent,
        content=req.content,
        context=req.context,
        urgency=req.urgency,
    )
    return {"message_id": message_id, "status": "sent"}


@app.post("/messages/broadcast")
def broadcast_message(agent_name: str, req: BroadcastRequest, auth: AuthContext = Depends(require_auth)):
    """Broadcast a message to all agents."""
    enforce_agent_identity(agent_name, auth)
    protocol = AgentProtocol(agent_name)
    message_ids = protocol.broadcast(
        intent=req.intent,
        content=req.content,
        context=req.context,
        urgency=req.urgency,
    )
    return {"message_ids": message_ids, "recipients": len(message_ids)}


@app.get("/messages/pending")
def get_pending_messages(agent_name: str, auth: AuthContext = Depends(require_auth)):
    """Get all pending messages for an agent."""
    enforce_agent_identity(agent_name, auth)
    protocol = AgentProtocol(agent_name)
    messages = protocol.get_pending()
    return {"agent": agent_name, "messages": messages, "count": len(messages)}


@app.post("/messages/{message_id}/acknowledge")
def acknowledge_message(agent_name: str, message_id: int, auth: AuthContext = Depends(require_auth)):
    """Acknowledge receipt of a message."""
    enforce_agent_identity(agent_name, auth)
    protocol = AgentProtocol(agent_name)
    success = protocol.acknowledge(message_id)
    if not success:
        raise HTTPException(status_code=404, detail="Message not found or not addressed to you")
    return {"status": "acknowledged"}


@app.post("/knowledge/share")
def share_knowledge(agent_name: str, req: ShareKnowledgeRequest, auth: AuthContext = Depends(require_auth)):
    """Share a knowledge entry with another agent."""
    enforce_agent_identity(agent_name, auth)
    protocol = AgentProtocol(agent_name)
    message_id = protocol.share_knowledge(
        to_agent=req.to_agent,
        entry_type=req.entry_type,
        title=req.title,
        description=req.description,
        context=req.context,
    )
    return {"message_id": message_id, "status": "shared"}


@app.post("/notify/change")
def notify_change(agent_name: str, req: NotifyChangeRequest, auth: AuthContext = Depends(require_auth)):
    """Notify affected agents about a code change."""
    enforce_agent_identity(agent_name, auth)
    protocol = AgentProtocol(agent_name)
    message_ids = protocol.notify_change(
        file_path=req.file_path,
        change_description=req.change_description,
        affected_agents=req.affected_agents,
    )
    return {"message_ids": message_ids, "notified": len(message_ids)}


@app.get("/agent/{agent_name}/activity")
def get_agent_activity(agent_name: str, limit: int = 20, auth: AuthContext = Depends(require_auth)):
    """Get recent activity of an agent."""
    # Use a different agent to query (the requesting agent)
    settings = get_settings()
    protocol = AgentProtocol(settings.mesh_node_name)
    activity = protocol.get_agent_activity(agent_name, limit=limit)
    return {"agent": agent_name, "activity": activity}


@app.get("/audit")
def get_audit_logs(limit: int = 50, actor: str | None = None, auth: AuthContext = Depends(require_auth)):
    """Return recent audit events for operational review."""
    db = get_session()
    try:
        query = db.query(AuditLog)
        if actor:
            query = query.filter(AuditLog.actor == actor)
        rows = query.order_by(AuditLog.created_at.desc()).limit(limit).all()
        return {
            "events": [
                {
                    "id": row.id,
                    "actor": row.actor,
                    "action": row.action,
                    "resource_type": row.resource_type,
                    "resource_id": row.resource_id,
                    "details": row.details,
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                }
                for row in rows
            ]
        }
    finally:
        db.close()


@app.websocket("/ws/messages/{agent_name}")
async def websocket_messages(agent_name: str, websocket: WebSocket, token: str | None = None):
    """Push pending messages to a connected agent over WebSocket."""
    settings = get_settings()
    if settings.mesh_api_token and token != settings.mesh_api_token:
        await websocket.close(code=1008)
        return

    await websocket.accept()
    protocol = AgentProtocol(agent_name)
    try:
        while True:
            messages = protocol.get_pending()
            for message in messages:
                await websocket.send_json(message)
            await asyncio.sleep(2)
    except WebSocketDisconnect:
        return
