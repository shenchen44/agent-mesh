"""Authentication helpers for the Agent Mesh API."""

from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from agent_mesh.config import get_settings

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass
class AuthContext:
    agent_name: str | None = None
    authenticated: bool = False


def require_auth(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    x_agent_name: str | None = Header(default=None, alias="X-Agent-Name"),
) -> AuthContext:
    """Require a shared API token when MESH_API_TOKEN is configured."""
    settings = get_settings()
    if not settings.mesh_api_token:
        return AuthContext(agent_name=x_agent_name, authenticated=False)

    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token",
        )
    if credentials.credentials != settings.mesh_api_token:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid bearer token",
        )
    return AuthContext(agent_name=x_agent_name, authenticated=True)


def enforce_agent_identity(agent_name: str, auth: AuthContext) -> None:
    """Prevent a caller from acting as a different agent when auth is enabled."""
    settings = get_settings()
    if not settings.mesh_api_token:
        return
    if not auth.agent_name:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-Agent-Name",
        )
    if auth.agent_name != agent_name:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Agent identity mismatch",
        )
