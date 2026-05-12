from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(Path(__file__).parent.parent / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = f"sqlite:///{Path(__file__).parent.parent / 'agent_mesh.db'}"
    openai_api_key: str = ""
    openai_model: str = "gpt-4.1-mini"
    openai_base_url: str | None = None
    embedding_api_key: str = ""
    embedding_base_url: str | None = None
    embedding_model: str = "text-embedding-3-small"
    mesh_api_port: int = 8100
    mesh_node_name: str = "local-node"
    mesh_server_url: str = ""
    mesh_api_token: str = ""
    github_webhook_secret: str = ""
    github_token: str = ""
    slack_webhook_url: str = ""
    feishu_webhook_url: str = ""
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
