"""External integration helpers for Agent Mesh."""

from __future__ import annotations

import hmac
import hashlib
import logging

import httpx

from agent_mesh.config import get_settings

logger = logging.getLogger(__name__)


def verify_github_signature(body: bytes, signature_header: str | None, secret: str) -> bool:
    """Validate GitHub's X-Hub-Signature-256 header."""
    if not secret:
        return True
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    provided = signature_header.split("=", 1)[1]
    return hmac.compare_digest(expected, provided)


def format_github_impact_comment(files: list[str], impacted_agents: list[dict]) -> str:
    """Create a compact Markdown comment for PR impact analysis."""
    lines = [
        "## Agent Mesh Impact Analysis",
        "",
        "**Changed files:**",
    ]
    lines.extend(f"- `{file_path}`" for file_path in files[:20])
    if len(files) > 20:
        lines.append(f"- ...and {len(files) - 20} more")

    lines.append("")
    if not impacted_agents:
        lines.append("No impacted agents were found from the current knowledge graph.")
        return "\n".join(lines)

    lines.append("**Likely affected people:**")
    for agent in impacted_agents:
        reasons = "; ".join(agent.get("reasons", [])[:3]) or "related history"
        lines.append(f"- **{agent['name']}** <{agent['email']}> - score `{agent['score']:.3f}`: {reasons}")
    return "\n".join(lines)


def post_github_comment(comments_url: str, body: str) -> bool:
    """Post a GitHub PR comment when GITHUB_TOKEN is configured."""
    settings = get_settings()
    if not settings.github_token or not comments_url:
        return False

    headers = {
        "Authorization": f"Bearer {settings.github_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    try:
        response = httpx.post(comments_url, headers=headers, json={"body": body}, timeout=15.0)
        response.raise_for_status()
        return True
    except Exception as exc:
        logger.warning("Failed to post GitHub comment: %s", exc)
        return False


def send_slack_notification(text: str) -> bool:
    settings = get_settings()
    if not settings.slack_webhook_url:
        return False
    try:
        response = httpx.post(settings.slack_webhook_url, json={"text": text}, timeout=8.0)
        response.raise_for_status()
        return True
    except Exception as exc:
        logger.warning("Failed to send Slack notification: %s", exc)
        return False


def send_feishu_notification(text: str) -> bool:
    settings = get_settings()
    if not settings.feishu_webhook_url:
        return False
    payload = {"msg_type": "text", "content": {"text": text}}
    try:
        response = httpx.post(settings.feishu_webhook_url, json=payload, timeout=8.0)
        response.raise_for_status()
        return True
    except Exception as exc:
        logger.warning("Failed to send Feishu notification: %s", exc)
        return False


def send_external_notifications(text: str) -> dict[str, bool]:
    return {
        "slack": send_slack_notification(text),
        "feishu": send_feishu_notification(text),
    }
