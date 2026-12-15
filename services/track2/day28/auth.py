import os
import time

import jwt

ISSUER = "vin-day28"
ALL = frozenset({"viewer", "analyst", "admin", "research"})
BUSINESS = ALL - {"research"}
WRITE = frozenset({"analyst", "admin"})
TOOL_ROLES = {
    "describe_dataset": ALL,
    "read_crm": BUSINESS,
    "read_erp": WRITE,
    "query_gold": BUSINESS,
    "get_lineage": BUSINESS,
    "search_documents": ALL,
    "get_document": ALL,
    "create_credit_request": WRITE,
    "run_python": BUSINESS,
    "ask_research_agent": WRITE,
}
DOCUMENT_ROLES = {
    "viewer": ["viewer"],
    "analyst": ["viewer", "analyst"],
    "admin": ["viewer", "analyst", "admin"],
    "research": ["viewer", "analyst"],
}


def issue(sub: str, role: str, ttl: int = 900) -> str:
    if not sub or role not in ALL or ttl < 1:
        raise ValueError("Invalid JWT claims")
    now = int(time.time())
    return jwt.encode(
        dict(iss=ISSUER, sub=sub, role=role, iat=now, exp=now + ttl),
        os.environ["JWT_SECRET"],
        algorithm="HS256",
    )


def verify(authorization: str) -> dict:
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise jwt.InvalidTokenError("Bearer token required")
    claims = jwt.decode(
        token,
        os.environ["JWT_SECRET"],
        algorithms=["HS256"],
        issuer=ISSUER,
        options={"require": ["exp", "sub", "role"]},
    )
    role = claims["role"]
    if not isinstance(role, str) or role not in ALL or not claims["sub"]:
        raise jwt.InvalidTokenError("Invalid subject or role")
    return claims


def authorize(claims: dict, tool: str) -> None:
    if claims["role"] not in TOOL_ROLES[tool]:
        raise PermissionError(f"Forbidden: {tool}")
