"""HTTP client for talking to a central Agent Mesh service."""

from __future__ import annotations

import httpx


class MeshClient:
    """Small synchronous client used by the CLI when MESH_SERVER_URL is set."""

    def __init__(self, base_url: str, token: str = "", agent_name: str | None = None):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.agent_name = agent_name

    def _headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if self.agent_name:
            headers["X-Agent-Name"] = self.agent_name
        return headers

    def _request(self, method: str, path: str, **kwargs):
        headers = kwargs.pop("headers", {})
        merged_headers = {**self._headers(), **headers}
        with httpx.Client(timeout=15.0) as client:
            response = client.request(
                method,
                f"{self.base_url}{path}",
                headers=merged_headers,
                **kwargs,
            )
            response.raise_for_status()
            return response.json()

    def impact(self, files: list[str], description: str | None = None, limit: int = 5, repo_path: str | None = None) -> dict:
        return self._request(
            "POST",
            "/impact",
            json={
                "files": files,
                "description": description,
                "limit": limit,
                "repo_path": repo_path,
            },
        )

    def send(self, from_agent: str, to_agent: str, intent: str, content: str, context: dict | None = None, urgency: str = "normal") -> dict:
        return self._request(
            "POST",
            "/messages/send",
            params={"agent_name": from_agent},
            headers={"X-Agent-Name": from_agent},
            json={
                "to_agent": to_agent,
                "intent": intent,
                "content": content,
                "context": context,
                "urgency": urgency,
            },
        )

    def inbox(self, agent_name: str) -> dict:
        return self._request(
            "GET",
            "/messages/pending",
            params={"agent_name": agent_name},
            headers={"X-Agent-Name": agent_name},
        )

    def notify_change(self, from_agent: str, file_path: str, description: str, affected_agents: list[str]) -> dict:
        return self._request(
            "POST",
            "/notify/change",
            params={"agent_name": from_agent},
            headers={"X-Agent-Name": from_agent},
            json={
                "file_path": file_path,
                "change_description": description,
                "affected_agents": affected_agents,
            },
        )
