"""FastAPI entrypoint for agent-api."""

from __future__ import annotations

import hmac
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Response, status
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from agent_runtime import AgentRuntime
from auth import (
    TOOL_ROLES,
    AuthError,
    is_tool_allowed,
    issue_token,
    normalize_tool_name,
    verify_token,
)
from clients import McpGatewayClient, ResearchA2AClient, SandboxClient
from config import load_settings
from metrics import AGENT_CHAT_SECONDS, AGENT_CHATS_TOTAL, AGENT_TOOL_DENIED_TOTAL
from tracing import TraceSession, create_langfuse_client

settings = load_settings()
mcp_client = McpGatewayClient(
    litellm_url=settings.litellm_url,
    litellm_api_key=settings.litellm_agent_key,
    cache_ttl_seconds=settings.mcp_cache_ttl_seconds,
)
sandbox_client = SandboxClient(base_url=settings.sandbox_url, token=settings.sandbox_token)
a2a_client = ResearchA2AClient(base_url=settings.a2a_url, token=settings.a2a_token)
langfuse_client = create_langfuse_client(
    host=settings.langfuse_host,
    public_key=settings.langfuse_public_key,
    secret_key=settings.langfuse_secret_key,
)
runtime: AgentRuntime | None = None


@asynccontextmanager
async def lifespan(_: FastAPI):
    global runtime
    runtime = AgentRuntime(
        settings=settings,
        mcp_client=mcp_client,
        sandbox_client=sandbox_client,
        a2a_client=a2a_client,
    )
    try:
        yield
    finally:
        if runtime is not None:
            runtime.close()


app = FastAPI(title="day28-agent-api", lifespan=lifespan)


class LoginRequest(BaseModel):
    username: str
    password: str


class ChatRequest(BaseModel):
    message: str = Field(min_length=1)
    thread_id: str | None = None


class ResumeRequest(BaseModel):
    thread_id: str = Field(min_length=1)
    approve: bool


class ToolCallRequest(BaseModel):
    tool: str = Field(min_length=1)
    args: dict[str, Any] = Field(default_factory=dict)


def _get_runtime() -> AgentRuntime:
    if runtime is None:
        raise HTTPException(status_code=503, detail="Agent runtime not initialized")
    return runtime


def require_user(
    authorization: str | None = Header(default=None),
) -> tuple[dict[str, Any], str]:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token",
        )
    token = authorization.removeprefix("Bearer ").strip()
    try:
        claims = verify_token(token, settings.jwt_secret, issuer=settings.jwt_issuer)
    except AuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc
    return claims, token


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/metrics")
def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/auth/login")
def login(req: LoginRequest) -> dict[str, str]:
    users = {
        "viewer": ("viewer", settings.viewer_password),
        "analyst": ("analyst", settings.analyst_password),
        "admin": ("admin", settings.admin_password),
    }
    entry = users.get(req.username)
    if entry is None or not entry[1] or not hmac.compare_digest(req.password, entry[1]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
        )
    role = entry[0]
    token = issue_token(
        sub=req.username,
        role=role,
        secret=settings.jwt_secret,
        ttl_seconds=settings.jwt_ttl_seconds,
        issuer=settings.jwt_issuer,
    )
    return {"access_token": token, "token_type": "bearer", "role": role}


@app.post("/chat")
def chat(
    req: ChatRequest,
    auth: tuple[dict[str, Any], str] = Depends(require_user),
) -> dict[str, Any]:
    claims, user_jwt = auth
    thread_id = req.thread_id or str(uuid.uuid4())
    session_id = f"{claims['sub']}:{thread_id}"
    trace = TraceSession(
        langfuse_client,
        session_id=session_id,
        user_id=str(claims["sub"]),
        metadata={"role": claims["role"], "endpoint": "/chat"},
    )
    started = time.monotonic()
    try:
        out = _get_runtime().chat(
            message=req.message,
            thread_id=thread_id,
            user_claims=claims,
            user_jwt=user_jwt,
            trace_session=trace,
        )
        AGENT_CHATS_TOTAL.labels(outcome=out["status"]).inc()
        trace.finish(output_data=out, status=out["status"])
        return {"thread_id": thread_id, **out}
    except Exception as exc:
        AGENT_CHATS_TOTAL.labels(outcome="error").inc()
        trace.finish(output_data={"error": str(exc)}, status="error")
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        AGENT_CHAT_SECONDS.observe(time.monotonic() - started)


@app.post("/chat/resume")
def resume(
    req: ResumeRequest,
    auth: tuple[dict[str, Any], str] = Depends(require_user),
) -> dict[str, Any]:
    claims, user_jwt = auth
    if claims["role"] not in ("analyst", "admin"):
        AGENT_TOOL_DENIED_TOTAL.labels(tool="create_credit_request", role=str(claims["role"])).inc()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only analyst or admin may approve or reject requests",
        )
    session_id = f"{claims['sub']}:{req.thread_id}"
    trace = TraceSession(
        langfuse_client,
        session_id=session_id,
        user_id=str(claims["sub"]),
        metadata={"role": claims["role"], "endpoint": "/chat/resume"},
    )
    started = time.monotonic()
    try:
        out = _get_runtime().resume(
            thread_id=req.thread_id,
            approve=req.approve,
            user_claims=claims,
            user_jwt=user_jwt,
            trace_session=trace,
        )
        AGENT_CHATS_TOTAL.labels(outcome=out["status"]).inc()
        trace.finish(output_data=out, status=out["status"])
        return {"thread_id": req.thread_id, **out}
    except Exception as exc:
        AGENT_CHATS_TOTAL.labels(outcome="error").inc()
        trace.finish(output_data={"error": str(exc)}, status="error")
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        AGENT_CHAT_SECONDS.observe(time.monotonic() - started)


@app.get("/threads/{thread_id}")
def get_thread(
    thread_id: str,
    auth: tuple[dict[str, Any], str] = Depends(require_user),
) -> dict[str, Any]:
    claims, _ = auth
    thread_key = f"{claims['sub']}:{thread_id}"
    state = _get_runtime().get_thread_state(thread_key)
    if state is None:
        raise HTTPException(status_code=404, detail="Thread not found")
    return {"thread_id": thread_id, **state}


@app.post("/tools/call")
def call_tool(
    req: ToolCallRequest,
    auth: tuple[dict[str, Any], str] = Depends(require_user),
) -> dict[str, Any]:
    claims, user_jwt = auth
    role = str(claims["role"])
    short = normalize_tool_name(req.tool)
    if short not in TOOL_ROLES:
        raise HTTPException(status_code=404, detail=f"Unknown tool: {req.tool}")
    if not is_tool_allowed(short, role):
        AGENT_TOOL_DENIED_TOTAL.labels(tool=short, role=role).inc()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Role '{role}' is not allowed to call '{short}'",
        )
    try:
        result = _get_runtime().execute_direct_tool(
            tool_name=short,
            args=req.args,
            user_jwt=user_jwt,
            role=role,
            thread_key=f"{claims['sub']}:direct",
        )
        return {"tool": short, "result": result}
    except PermissionError as exc:
        AGENT_TOOL_DENIED_TOTAL.labels(tool=short, role=role).inc()
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/sandbox/probe")
def sandbox_probe(
    auth: tuple[dict[str, Any], str] = Depends(require_user),
) -> dict[str, Any]:
    _ = auth
    try:
        return sandbox_client.probe()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Sandbox probe failed: {exc}") from exc
