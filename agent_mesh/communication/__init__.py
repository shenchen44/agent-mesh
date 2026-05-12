"""Agent-to-Agent communication protocol.

This module implements a simple message-passing protocol for agents
to communicate with each other through the mesh network.
"""

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone

from agent_mesh.db import get_session, init_db
from agent_mesh.integrations import send_external_notifications
from agent_mesh.models import AgentMessage, AuditLog, KnowledgeEntry, Person

logger = logging.getLogger(__name__)

VALID_URGENCY = {"low", "normal", "high", "critical"}


def _add_audit(db, actor: str, action: str, resource_type: str, resource_id: str | None, details: dict | None = None) -> None:
    db.add(AuditLog(
        actor=actor,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        details=details,
    ))


@dataclass
class MeshMessage:
    """A message sent between agents."""
    from_agent: str
    to_agent: str
    intent: str  # "notification", "query", "response", "broadcast"
    content: str
    context: dict = field(default_factory=dict)
    urgency: str = "normal"


class AgentProtocol:
    """Agent-to-Agent communication layer.

    Handles:
    - Sending messages between agents
    - Broadcasting to all agents
    - Querying agent capabilities
    - Sharing knowledge entries
    """

    def __init__(self, agent_name: str):
        self.agent_name = agent_name
        init_db()

    def send(self, to_agent: str, intent: str, content: str,
             context: dict | None = None, urgency: str = "normal") -> int:
        """Send a message to another agent."""
        if urgency not in VALID_URGENCY:
            raise ValueError(f"Invalid urgency: {urgency}")

        db = get_session()
        try:
            message = AgentMessage(
                from_agent=self.agent_name,
                to_agent=to_agent,
                intent=intent,
                content=content,
                context=context,
                urgency=urgency,
                status="pending",
            )
            db.add(message)
            db.flush()
            _add_audit(
                db,
                actor=self.agent_name,
                action="message.sent",
                resource_type="agent_message",
                resource_id=str(message.id),
                details={"to_agent": to_agent, "intent": intent, "urgency": urgency},
            )
            db.commit()
            db.refresh(message)
            send_external_notifications(
                f"[Agent Mesh] {self.agent_name} -> {to_agent} [{intent}]: {content[:500]}"
            )
            logger.info(f"Message sent: {self.agent_name} -> {to_agent} [{intent}]")
            return message.id
        finally:
            db.close()

    def broadcast(self, intent: str, content: str,
                  context: dict | None = None, urgency: str = "normal") -> list[int]:
        """Broadcast a message to all known agents."""
        db = get_session()
        try:
            # Find all unique agents that have messages or are people
            known_agents = set()
            for person in db.query(Person).all():
                known_agents.add(person.email)

            message_ids = []
            for agent in known_agents:
                if agent != self.agent_name:
                    message = AgentMessage(
                        from_agent=self.agent_name,
                        to_agent=agent,
                        intent=intent,
                        content=content,
                        context=context,
                        urgency=urgency,
                        status="pending",
                    )
                    db.add(message)
                    db.flush()
                    _add_audit(
                        db,
                        actor=self.agent_name,
                        action="message.broadcast",
                        resource_type="agent_message",
                        resource_id=str(message.id),
                        details={"to_agent": agent, "intent": intent, "urgency": urgency},
                    )
                    message_ids.append(message.id)

            db.commit()
            logger.info(f"Broadcast sent: {self.agent_name} -> {len(message_ids)} agents [{intent}]")
            return message_ids
        finally:
            db.close()

    def get_pending(self) -> list[dict]:
        """Get all pending messages for this agent."""
        db = get_session()
        try:
            messages = (
                db.query(AgentMessage)
                .filter(
                    AgentMessage.to_agent == self.agent_name,
                    AgentMessage.status == "pending",
                )
                .order_by(AgentMessage.created_at.asc())
                .all()
            )

            result = []
            for msg in messages:
                result.append({
                    "id": msg.id,
                    "from": msg.from_agent,
                    "intent": msg.intent,
                    "content": msg.content,
                    "context": msg.context,
                    "urgency": msg.urgency,
                    "created_at": msg.created_at.isoformat() if msg.created_at else None,
                })
                # Mark as delivered
                msg.status = "delivered"
                msg.delivered_at = datetime.now(timezone.utc)
                _add_audit(
                    db,
                    actor=self.agent_name,
                    action="message.delivered",
                    resource_type="agent_message",
                    resource_id=str(msg.id),
                    details={"from_agent": msg.from_agent, "intent": msg.intent},
                )

            db.commit()
            return result

        finally:
            db.close()

    def acknowledge(self, message_id: int) -> bool:
        """Acknowledge receipt of a message."""
        db = get_session()
        try:
            msg = db.query(AgentMessage).filter(AgentMessage.id == message_id).first()
            if msg and msg.to_agent == self.agent_name:
                msg.status = "acknowledged"
                _add_audit(
                    db,
                    actor=self.agent_name,
                    action="message.acknowledged",
                    resource_type="agent_message",
                    resource_id=str(msg.id),
                    details={"from_agent": msg.from_agent, "intent": msg.intent},
                )
                db.commit()
                return True
            return False
        finally:
            db.close()

    def share_knowledge(self, to_agent: str, entry_type: str, title: str,
                        description: str, context: dict | None = None) -> int:
        """Share a knowledge entry with another agent."""
        db = get_session()
        try:
            # Create knowledge entry
            entry = KnowledgeEntry(
                person_id=None,  # Shared knowledge, not tied to a person
                entry_type=entry_type,
                title=title,
                description=description,
                context=context,
                confidence=0.6,
            )
            db.add(entry)
            db.flush()
            _add_audit(
                db,
                actor=self.agent_name,
                action="knowledge.shared",
                resource_type="knowledge",
                resource_id=str(entry.id),
                details={"to_agent": to_agent, "entry_type": entry_type},
            )
            db.commit()

            # Notify the other agent
            return self.send(
                to_agent=to_agent,
                intent="knowledge_share",
                content=f"New knowledge shared: {title}",
                context={"knowledge_id": entry.id, "entry_type": entry_type},
            )
        finally:
            db.close()

    def notify_change(self, file_path: str, change_description: str,
                      affected_agents: list[str]) -> list[int]:
        """Notify affected agents about a code change."""
        message_ids = []
        for agent in affected_agents:
            mid = self.send(
                to_agent=agent,
                intent="change_notification",
                content=f"Code change in {file_path}: {change_description}",
                context={
                    "file_path": file_path,
                    "change_type": "code_modification",
                },
                urgency="normal",
            )
            message_ids.append(mid)
        return message_ids

    def get_agent_activity(self, agent_name: str, limit: int = 20) -> list[dict]:
        """Get recent activity of another agent."""
        db = get_session()
        try:
            messages = (
                db.query(AgentMessage)
                .filter(
                    (AgentMessage.from_agent == agent_name) |
                    (AgentMessage.to_agent == agent_name),
                )
                .order_by(AgentMessage.created_at.desc())
                .limit(limit)
                .all()
            )

            return [
                {
                    "id": msg.id,
                    "from": msg.from_agent,
                    "to": msg.to_agent,
                    "intent": msg.intent,
                    "content": msg.content[:200],
                    "status": msg.status,
                    "created_at": msg.created_at.isoformat() if msg.created_at else None,
                }
                for msg in messages
            ]

        finally:
            db.close()
