"""HTTP clients for LiteLLM /mcp gateway, sandbox-runner, and research-agent (A2A)."""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from auth import normalize_tool_name


def _parse_mcp_response(resp: httpx.Response) -> dict[str, Any]:
    """Parse either application/json or text/event-stream MCP Streamable HTTP response."""
    ctype = (resp.headers.get("content-type") or "").lower()
    if "text/event-stream" in ctype:
        last_payload: dict[str, Any] = {}
        for line in resp.text.splitlines():
            line = line.strip()
            if line.startswith("data:"):
                raw = line[5:].strip()
                if not raw or raw == "[DONE]":
                    continue
                try:
                    parsed = json.loads(raw)
                    if isinstance(parsed, dict):
                        last_payload = parsed
                except json.JSONDecodeError:
                    continue
        if last_payload:
            return last_payload
    return resp.json()


def _unwrap_mcp_result(payload: dict[str, Any]) -> Any:
    """Extract structured tool output from JSON-RPC MCP response."""
    if "error" in payload and payload["error"]:
        err = payload["error"]
        msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
        raise RuntimeError(f"MCP error: {msg}")
    result = payload.get("result", payload)
    if isinstance(result, dict):
        if result.get("isError"):
            content = result.get("content") or []
            texts = [c.get("text", "") for c in content if isinstance(c, dict)]
            msg = " ".join(t for t in texts if t) or "MCP tool returned error"
            if "forbidden" in msg.lower():
                raise PermissionError(msg)
            raise RuntimeError(msg)
        if "structuredContent" in result and result["structuredContent"] is not None:
            return result["structuredContent"]
        content = result.get("content")
        if isinstance(content, list) and content:
            texts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("text")]
            if len(texts) == 1:
                try:
                    return json.loads(texts[0])
                except json.JSONDecodeError:
                    return texts[0]
            if texts:
                return "\n".join(texts)
    return result


@dataclass
class _CachedTools:
    expires_at: float
    tools: list[dict[str, Any]]


class McpGatewayClient:
    """Client for LiteLLM /mcp endpoint forwarding user JWT and traceparent."""

    def __init__(
        self,
        litellm_url: str,
        litellm_api_key: str,
        cache_ttl_seconds: int = 300,
    ) -> None:
        self.endpoint = f"{litellm_url}/mcp"
        self.litellm_api_key = litellm_api_key
        self.cache_ttl_seconds = cache_ttl_seconds
        self._role_cache: dict[str, _CachedTools] = {}
        self._tool_raw_names: dict[str, str] = {}

    def _headers(self, user_jwt: str, traceparent: str | None = None) -> dict[str, str]:
        bearer = f"Bearer {user_jwt}"
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "x-mcp-data-authorization": bearer,
            "x-mcp-knowledge-authorization": bearer,
            "x-mcp-actions-authorization": bearer,
        }
        if self.litellm_api_key:
            headers["x-litellm-api-key"] = f"Bearer {self.litellm_api_key}"
        if traceparent:
            headers["traceparent"] = traceparent
        return headers

    def _rpc_with_session(
        self,
        method: str,
        params: dict[str, Any],
        user_jwt: str,
        traceparent: str | None = None,
        timeout: float = 30.0,
    ) -> tuple[int, dict[str, Any]]:
        headers = self._headers(user_jwt, traceparent)
        init_body = {
            "jsonrpc": "2.0",
            "id": str(uuid.uuid4()),
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "day28-agent-api", "version": "1.0.0"},
            },
        }
        rpc_body = {
            "jsonrpc": "2.0",
            "id": str(uuid.uuid4()),
            "method": method,
            "params": params,
        }
        with httpx.Client(timeout=timeout) as client:
            init_resp = client.post(self.endpoint, json=init_body, headers=headers)
            if init_resp.status_code in (401, 403):
                return init_resp.status_code, {}
            init_resp.raise_for_status()
            sid = init_resp.headers.get("mcp-session-id")
            call_headers = dict(headers)
            if sid:
                call_headers["mcp-session-id"] = sid
            resp = client.post(self.endpoint, json=rpc_body, headers=call_headers)
            if resp.status_code in (401, 403):
                return resp.status_code, {}
            resp.raise_for_status()
            return resp.status_code, _parse_mcp_response(resp)

    def list_tools(
        self, role: str, user_jwt: str, traceparent: str | None = None
    ) -> list[dict[str, Any]]:
        now = time.monotonic()
        cached = self._role_cache.get(role)
        if cached and cached.expires_at > now:
            return cached.tools

        status_code, payload = self._rpc_with_session(
            "tools/list", {}, user_jwt=user_jwt, traceparent=traceparent, timeout=20.0
        )
        if status_code in (401, 403):
            raise PermissionError(f"Gateway denied tools/list: HTTP {status_code}")

        result = payload.get("result") or {}
        tools = result.get("tools") or []
        for tool in tools:
            raw_name = tool.get("name", "")
            short = normalize_tool_name(raw_name)
            if short:
                self._tool_raw_names[short] = raw_name

        self._role_cache[role] = _CachedTools(
            expires_at=now + self.cache_ttl_seconds,
            tools=tools,
        )
        return tools

    def call_tool(
        self,
        short_name: str,
        arguments: dict[str, Any],
        user_jwt: str,
        role: str,
        traceparent: str | None = None,
    ) -> Any:
        raw_name = self._tool_raw_names.get(short_name)
        if not raw_name:
            # Refresh once to resolve gateway-prefixed tool names if needed
            try:
                self.list_tools(role=role, user_jwt=user_jwt, traceparent=traceparent)
                raw_name = self._tool_raw_names.get(short_name, short_name)
            except Exception:
                raw_name = short_name

        status_code, payload = self._rpc_with_session(
            "tools/call",
            {"name": raw_name, "arguments": arguments},
            user_jwt=user_jwt,
            traceparent=traceparent,
            timeout=30.0,
        )
        if status_code in (401, 403):
            raise PermissionError(f"Gateway denied tool {short_name}: HTTP {status_code}")
        return _unwrap_mcp_result(payload)


class SandboxClient:
    """HTTP client for internal sandbox-runner service."""

    def __init__(self, base_url: str, token: str) -> None:
        self.base_url = base_url
        self.token = token

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def probe(self) -> dict[str, Any]:
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(f"{self.base_url}/probe", headers=self._headers())
            resp.raise_for_status()
            return resp.json()

    def run(self, code: str) -> dict[str, Any]:
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(
                f"{self.base_url}/run",
                json={"code": code},
                headers=self._headers(),
            )
            resp.raise_for_status()
            return resp.json()


class ResearchA2AClient:
    """JSON-RPC A2A client for research-agent."""

    def __init__(self, base_url: str, token: str) -> None:
        self.base_url = base_url
        self.token = token

    def ask(self, question: str, traceparent: str | None = None) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }
        if traceparent:
            headers["traceparent"] = traceparent

        rpc_body = {
            "jsonrpc": "2.0",
            "id": str(uuid.uuid4()),
            "method": "message/send",
            "params": {
                "message": {
                    "role": "user",
                    "messageId": str(uuid.uuid4()),
                    "parts": [{"kind": "text", "text": question}],
                }
            },
        }
        with httpx.Client(timeout=90.0) as client:
            resp = client.post(f"{self.base_url}/", json=rpc_body, headers=headers)
            resp.raise_for_status()
            payload = resp.json()

        if "error" in payload and payload["error"]:
            raise RuntimeError(f"A2A error: {payload['error']}")

        result = payload.get("result") or {}
        artifacts = result.get("artifacts") or []
        extracted: dict[str, Any] = {"raw": result}
        for art in artifacts:
            if not isinstance(art, dict):
                continue
            name = art.get("name") or ""
            parts = art.get("parts") or []
            text_vals = [p.get("text") for p in parts if isinstance(p, dict) and p.get("text")]
            data_vals = [p.get("data") for p in parts if isinstance(p, dict) and p.get("data") is not None]
            if name == "answer":
                extracted["answer"] = "\n".join(text_vals) if text_vals else (data_vals[0] if data_vals else "")
            elif name == "sources":
                if data_vals:
                    extracted["sources"] = data_vals[0]
                elif len(text_vals) == 1:
                    try:
                        extracted["sources"] = json.loads(text_vals[0])
                    except json.JSONDecodeError:
                        extracted["sources"] = text_vals
                else:
                    extracted["sources"] = text_vals
        if "answer" not in extracted:
            status_msg = (result.get("status") or {}).get("message") or {}
            parts = status_msg.get("parts") or []
            extracted["answer"] = "\n".join(
                p.get("text", "") for p in parts if isinstance(p, dict) and p.get("text")
            )
        return extracted
