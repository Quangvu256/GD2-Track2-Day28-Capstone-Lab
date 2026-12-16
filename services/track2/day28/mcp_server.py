import hashlib
import os
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
from typing import Annotated, Literal

import httpx
import jwt
import psycopg
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from prometheus_client import Counter, make_asgi_app
from psycopg.rows import dict_row
from pydantic import Field
from starlette.responses import JSONResponse

from day28.auth import DOCUMENT_ROLES, authorize, verify

SERVER = os.environ["MCP_SERVER"]
PORT = int(os.environ.get("PORT", "8000"))
HOST_PORT = os.environ.get("HOST_PORT", "").strip()
_allowed_hosts = [f"{SERVER}:{PORT}", f"localhost:{PORT}", f"127.0.0.1:{PORT}"]
_allowed_origins = [f"http://localhost:{PORT}", f"http://127.0.0.1:{PORT}"]
if HOST_PORT:
    _allowed_hosts.extend([f"localhost:{HOST_PORT}", f"127.0.0.1:{HOST_PORT}"])
    _allowed_origins.extend([f"http://localhost:{HOST_PORT}", f"http://127.0.0.1:{HOST_PORT}"])
mcp = FastMCP(
    SERVER,
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(
        allowed_hosts=_allowed_hosts,
        allowed_origins=_allowed_origins,
    ),
)
caller = ContextVar("caller")
calls = Counter("day28_mcp_tool_calls_total", "MCP tool calls", ["tool", "outcome"])
denied = Counter("day28_mcp_tool_denied_total", "MCP denied calls", ["tool", "role"])
Limit = Annotated[int, Field(ge=1, le=100)]
Text = Annotated[str, Field(min_length=1, max_length=4000)]


def tool(function):
    name = function.__name__
    calls.labels(name, "ok")

    @wraps(function)
    async def audited(*args, **kwargs):
        claims = caller.get()
        try:
            authorize(claims, name)
        except PermissionError:
            denied.labels(name, claims["role"]).inc()
            calls.labels(name, "denied").inc()
            raise
        try:
            result = await function(*args, **kwargs)
        except (httpx.HTTPError, psycopg.Error):
            calls.labels(name, "error").inc()
            raise RuntimeError("Upstream service failed") from None
        except Exception:
            calls.labels(name, "error").inc()
            raise
        calls.labels(name, "ok").inc()
        return result

    return mcp.tool()(audited)


async def get_json(base, path, headers=None, params=None):
    async with httpx.AsyncClient(base_url=base, headers=headers, timeout=20) as client:
        response = await client.get(path, params=params)
        response.raise_for_status()
        return response.json()


async def pipeline(path, **params):
    return await get_json(
        os.environ["PIPELINE_URL"],
        path,
        {"Authorization": "Bearer " + os.environ["PIPELINE_TOKEN"]},
        params,
    )


def database():
    dsn = os.environ.get("POSTGRES_DSN") or os.environ["APP_DB_URL"]
    return psycopg.AsyncConnection.connect(dsn, row_factory=dict_row)


async def read_rows(table, columns, filters, limit):
    predicates = [(key, value) for key, value in filters.items() if value is not None]
    # Identifiers come from fixed tool definitions. User values are bound parameters.
    where = " AND ".join(f"{key} = %s" for key, _ in predicates) or "TRUE"
    async with await database() as connection:
        cursor = await connection.execute(
            f"SELECT {columns} FROM {table} WHERE {where} ORDER BY id LIMIT %s",
            [value for _, value in predicates] + [limit],
        )
        return await cursor.fetchall()


if SERVER == "mcp-data":
    @tool
    async def describe_dataset(name: str | None = None) -> dict:
        """Describe available datasets and their fields. Optional name selects one dataset. Available to all roles."""
        datasets = {
            "crm.accounts": ["id", "display_name", "region", "segment", "status", "credit_vnd", "updated_at"],
            "erp.orders": ["id", "account_id", "amount_vnd", "status", "updated_at"],
            "erp.credit_requests": ["id", "account_id", "requested_vnd", "reason", "status", "updated_at"],
            "gold.account_facts": ["account_id", "credit_vnd", "confirmed_total_vnd"],
            "gold.region_summary": ["region"],
        }
        if name is None:
            return datasets
        if name not in datasets:
            raise ValueError("Unknown dataset")
        return {name: datasets[name]}

    @tool
    async def read_crm(account_id: str | None = None, region: str | None = None,
                       segment: str | None = None, limit: Limit = 20) -> dict:
        """Read CRM accounts, optionally filtered by account ID, region, and segment. Viewer, analyst, and admin only."""
        rows = await read_rows(
            "crm.accounts", "*", dict(id=account_id, region=region, segment=segment), limit
        )
        return {"rows": rows}

    @tool
    async def read_erp(account_id: str | None = None, kind: Literal["orders", "credit_requests"] = "orders",
                       status: str | None = None, limit: Limit = 20) -> dict:
        """Read ERP orders or credit requests for an optional account and status. Analyst or admin only."""
        columns = {
            "orders": "id, account_id, amount_vnd, status, updated_at",
            "credit_requests": "id, account_id, requested_vnd, reason, status, updated_at",
        }
        rows = await read_rows(f"erp.{kind}", columns[kind], dict(account_id=account_id, status=status), limit)
        return {"rows": rows}

    @tool
    async def query_gold(view: Literal["account_facts", "region_summary"], account_id: str | None = None) -> dict:
        """Read published Gold facts for an account ID or a regional summary. Viewer, analyst, and admin only."""
        if view == "account_facts":
            if not account_id or not account_id.startswith("C-") or not account_id[2:].isdigit():
                raise ValueError("account_facts requires a valid account_id")
            result = await pipeline(f"/facts/{account_id}")
        else:
            result = await pipeline("/gold/region_summary")
        if isinstance(result, dict) and "gold_version" in result:
            return result
        raise RuntimeError("Pipeline must return gold_version with published rows")

    @tool
    async def get_lineage(limit: Limit = 20) -> dict:
        """Read recent OpenLineage events, up to limit. Viewer, analyst, and admin only."""
        result = await pipeline("/lineage/events", limit=limit)
        return result if isinstance(result, dict) else {"events": result}


def visibility(*conditions):
    return {
        "must": [
            {"key": "min_role", "match": {"any": DOCUMENT_ROLES[caller.get()["role"]]}},
            *conditions,
        ]
    }


async def qdrant(path, body):
    async with httpx.AsyncClient(
        base_url=os.environ["QDRANT_URL"],
        headers={"api-key": os.environ["QDRANT_API_KEY"]},
        timeout=20,
    ) as client:
        collection = os.environ.get("QDRANT_COLLECTION", "docs")
        response = await client.post(f"/collections/{collection}/points/{path}", json=body)
        response.raise_for_status()
        return response.json()["result"]


def document_payload(point):
    payload = point["payload"]
    return {**payload, "id": payload.get("id") or payload["doc_id"]}


if SERVER == "mcp-knowledge":
    @tool
    async def search_documents(query: Text, top_k: Annotated[int, Field(ge=1, le=20)] = 4,
                               category: str | None = None) -> dict:
        """Find Vietnamese policy evidence by meaning. Optional category and top_k narrow results. All roles with document-level filtering."""
        key_path = Path("/keys/knowledge")
        key = key_path.read_text(encoding="ascii").strip() if key_path.is_file() else ""
        if not key:
            key = os.environ["LITELLM_API_KEY"]
        prefix = os.environ.get("EMBED_QUERY_PREFIX", "")
        async with httpx.AsyncClient(
            base_url=os.environ["LITELLM_URL"], headers={"Authorization": "Bearer " + key}, timeout=45
        ) as client:
            response = await client.post("/v1/embeddings", json={"model": "embed", "input": f"{prefix}{query}"})
            response.raise_for_status()
            vector = response.json()["data"][0]["embedding"]
        if len(vector) != 384:
            raise RuntimeError("Embedding model must return 384 dimensions")
        conditions = [{"key": "category", "match": {"value": category}}] if category else []
        result = await qdrant("query", {
            "query": vector, "filter": visibility(*conditions), "limit": top_k, "with_payload": True,
        })
        return {"documents": [{**document_payload(point), "score": point["score"]} for point in result["points"]]}

    @tool
    async def get_document(doc_id: Text) -> dict:
        """Read one policy document by DOC ID if visible to the caller. Available to all roles."""
        result = await qdrant("scroll", {
            "filter": visibility({"should": [
                {"key": "id", "match": {"value": doc_id}},
                {"key": "doc_id", "match": {"value": doc_id}},
            ]}),
            "limit": 1,
            "with_payload": True,
        })
        points = result["points"]
        return {"document": document_payload(points[0]) if points else None}


if SERVER == "mcp-actions":
    @tool
    async def create_credit_request(
        account_id: Text,
        requested_vnd: Annotated[int, Field(strict=True, gt=0, le=5_000_000_000)],
        reason: Text,
        idempotency_key: Annotated[str, Field(min_length=8, max_length=80)],
    ) -> dict:
        """Submit a human-approved credit request. Analyst/admin only. Reuse the same idempotency key and inputs on retry."""
        if not reason.strip() or not idempotency_key.strip():
            raise ValueError("Reason and idempotency key must contain non-whitespace characters")
        digest = hashlib.sha256(idempotency_key.encode()).digest()
        number = int.from_bytes(digest[:6], "big")
        lock = int.from_bytes(digest[:8], "big", signed=True)
        async with await database() as connection:
            await connection.execute("SELECT pg_advisory_xact_lock(%s::bigint)", (lock,))
            cursor = await connection.execute(
                """SELECT id, account_id, requested_vnd, reason, status
                   FROM erp.credit_requests WHERE idempotency_key = %s""",
                (idempotency_key,),
            )
            existing = await cursor.fetchone()
            if existing:
                if (existing["account_id"], existing["requested_vnd"], existing["reason"]) != (
                    account_id, requested_vnd, reason
                ):
                    raise ValueError("Idempotency key is already used with different inputs")
                return dict(request_id=existing["id"], status=existing["status"], created=False, idempotent_replay=True)
            cursor = await connection.execute("SELECT 1 FROM crm.accounts WHERE id = %s", (account_id,))
            if await cursor.fetchone() is None:
                raise ValueError("Account does not exist")
            request_id = f"R-{number}"
            await connection.execute(
                """INSERT INTO erp.credit_requests
                   (id, account_id, requested_vnd, reason, status, idempotency_key, updated_at)
                   VALUES (%s, %s, %s, %s, 'submitted', %s, NOW())""",
                (request_id, account_id, requested_vnd, reason, idempotency_key),
            )
        return dict(request_id=request_id, status="submitted", created=True, idempotent_replay=False)


mcp_app = mcp.streamable_http_app()
metrics = make_asgi_app()


async def app(scope, receive, send):
    if scope["type"] != "http":
        await mcp_app(scope, receive, send)
        return
    if scope["path"] == "/health":
        await JSONResponse({"status": "ok"})(scope, receive, send)
        return
    if scope["path"] == "/metrics":
        await metrics(scope, receive, send)
        return
    headers = dict(scope["headers"])
    try:
        claims = verify(headers.get(b"authorization", b"").decode("latin-1"))
    except jwt.InvalidTokenError:
        await JSONResponse({"error": "Unauthorized"}, 401, {"WWW-Authenticate": "Bearer"})(scope, receive, send)
        return
    token = caller.set(claims)
    try:
        await mcp_app(scope, receive, send)
    finally:
        caller.reset(token)
