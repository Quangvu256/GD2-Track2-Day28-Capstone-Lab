"""Environment-driven settings for agent-api."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    jwt_secret: str
    jwt_issuer: str
    jwt_ttl_seconds: int
    litellm_url: str
    litellm_agent_key: str
    agent_db_url: str
    sandbox_url: str
    sandbox_token: str
    a2a_url: str
    a2a_token: str
    analyst_password: str
    viewer_password: str
    admin_password: str
    langfuse_host: str
    langfuse_public_key: str
    langfuse_secret_key: str
    llm_model_alias: str
    llm_max_tokens: int
    mcp_cache_ttl_seconds: int
    allow_memory_checkpointer: bool


def load_settings() -> Settings:
    analyst_pw = os.getenv("ANALYST_PASSWORD", "")
    key_file = Path("/keys/agent-api")
    litellm_agent_key = (
        key_file.read_text(encoding="ascii").strip() if key_file.is_file() else ""
    ) or os.getenv("LITELLM_AGENT_KEY", "")
    return Settings(
        jwt_secret=os.getenv("JWT_SECRET", ""),
        jwt_issuer=os.getenv("JWT_ISSUER", "vin-day28"),
        jwt_ttl_seconds=int(os.getenv("JWT_TTL_SECONDS", "3600")),
        litellm_url=os.getenv("LITELLM_URL", "http://litellm:4000").rstrip("/"),
        litellm_agent_key=litellm_agent_key,
        agent_db_url=os.getenv("AGENT_DB_URL", ""),
        sandbox_url=os.getenv("SANDBOX_URL", "http://sandbox-runner:8000").rstrip("/"),
        sandbox_token=os.getenv("SANDBOX_TOKEN", ""),
        a2a_url=os.getenv("A2A_URL", "http://research-agent:8000").rstrip("/"),
        a2a_token=os.getenv("A2A_TOKEN", ""),
        analyst_password=analyst_pw,
        viewer_password=os.getenv("VIEWER_PASSWORD", ""),
        admin_password=os.getenv("ADMIN_PASSWORD", analyst_pw),
        langfuse_host=os.getenv("LANGFUSE_HOST", "http://langfuse-web:3000").rstrip("/"),
        langfuse_public_key=os.getenv("LANGFUSE_PUBLIC_KEY", ""),
        langfuse_secret_key=os.getenv("LANGFUSE_SECRET_KEY", ""),
        llm_model_alias=os.getenv("LLM_MODEL_ALIAS", "llm"),
        llm_max_tokens=int(os.getenv("LLM_MAX_TOKENS", "4096")),
        mcp_cache_ttl_seconds=int(os.getenv("MCP_CACHE_TTL_SECONDS", "300")),
        allow_memory_checkpointer=os.getenv("ALLOW_MEMORY_CHECKPOINTER", "0") == "1",
    )
