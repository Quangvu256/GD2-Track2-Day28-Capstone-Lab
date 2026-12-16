"""JWT authentication, RBAC matrix, and HITL argument/idempotency helpers."""

from __future__ import annotations

import hashlib
import re
import time
from typing import Any

VALID_ROLES = frozenset({"viewer", "analyst", "admin", "research"})

TOOL_ROLES: dict[str, frozenset[str]] = {
    "describe_dataset": frozenset({"viewer", "analyst", "admin", "research"}),
    "read_crm": frozenset({"viewer", "analyst", "admin"}),
    "read_erp": frozenset({"analyst", "admin"}),
    "query_gold": frozenset({"viewer", "analyst", "admin"}),
    "get_lineage": frozenset({"viewer", "analyst", "admin"}),
    "search_documents": frozenset({"viewer", "analyst", "admin", "research"}),
    "get_document": frozenset({"viewer", "analyst", "admin", "research"}),
    "create_credit_request": frozenset({"analyst", "admin"}),
    "run_python": frozenset({"viewer", "analyst", "admin"}),
    "ask_research_agent": frozenset({"analyst", "admin"}),
}

ACCOUNT_ID_RE = re.compile(r"^C-\d+$")
MAX_CREDIT_REQUEST_VND = 5_000_000_000


class AuthError(Exception):
    """Raised when JWT validation fails."""


def issue_token(
    sub: str,
    role: str,
    secret: str,
    ttl_seconds: int = 3600,
    issuer: str = "vin-day28",
) -> str:
    """Sign an HS256 JWT with mandatory sub, role, iss, iat, exp claims."""
    import jwt

    if not secret:
        raise AuthError("JWT secret is not configured")
    if role not in VALID_ROLES:
        raise AuthError(f"Invalid role: {role}")
    now = int(time.time())
    payload = {
        "iss": issuer,
        "sub": sub,
        "role": role,
        "iat": now,
        "exp": now + ttl_seconds,
    }
    return jwt.encode(payload, secret, algorithm="HS256")


def verify_token(
    token: str,
    secret: str,
    issuer: str = "vin-day28",
) -> dict[str, Any]:
    """Verify HS256 JWT strictly (never accepting alg=none)."""
    import jwt

    if not secret:
        raise AuthError("JWT secret is not configured")
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            issuer=issuer,
            options={"require": ["exp", "sub", "role", "iss"]},
        )
    except jwt.PyJWTError as exc:
        raise AuthError(f"Invalid token: {exc}") from exc

    role = claims.get("role")
    sub = claims.get("sub")
    if role not in VALID_ROLES:
        raise AuthError(f"Unsupported role: {role}")
    if not isinstance(sub, str) or not sub.strip():
        raise AuthError("Missing subject claim")
    return claims


def normalize_tool_name(raw_name: str) -> str:
    """Normalize prefixed gateway tool names (e.g. mcp_data-read_crm) to short name."""
    name = raw_name.strip()
    for sep in ("__", "-", "/"):
        if sep in name:
            prefix, candidate = name.rsplit(sep, 1)
            if candidate in TOOL_ROLES and (
                prefix in {"data", "knowledge", "actions"} or prefix.startswith("mcp")
            ):
                return candidate
    return name


def is_tool_allowed(tool_name: str, role: str) -> bool:
    """Return True iff role is authorized to invoke tool_name."""
    short = normalize_tool_name(tool_name)
    allowed = TOOL_ROLES.get(short)
    if allowed is None:
        return False
    return role in allowed


def validate_credit_request_args(
    account_id: Any, requested_vnd: Any, reason: Any
) -> str | None:
    """Validate credit request arguments prior to human-in-the-loop interrupt."""
    if not isinstance(account_id, str) or not ACCOUNT_ID_RE.match(account_id.strip()):
        return "account_id phải có dạng C-<số> (ví dụ C-1001)"
    if isinstance(requested_vnd, bool) or not isinstance(requested_vnd, (int, float)):
        return "requested_vnd phải là số nguyên dương"
    amount = int(requested_vnd)
    if amount <= 0 or amount > MAX_CREDIT_REQUEST_VND:
        return f"requested_vnd phải nằm trong khoảng 1..{MAX_CREDIT_REQUEST_VND}"
    if not isinstance(reason, str) or not reason.strip():
        return "reason không được rỗng"
    return None


def make_idempotency_key(
    thread_key: str, account_id: str, requested_vnd: int, reason: str
) -> str:
    """Derive a deterministic 8-80 char idempotency key from user intent."""
    normalized = f"{thread_key}|{account_id.strip()}|{int(requested_vnd)}|{reason.strip()}"
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]
    return f"cr-{digest}"
