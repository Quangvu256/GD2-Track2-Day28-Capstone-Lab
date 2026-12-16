from contextlib import asynccontextmanager

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from day28.auth import TOOL_ROLES, verify
from day28.telemetry import traced_headers

MCP_TOOLS = {
    "data": {"describe_dataset", "read_crm", "read_erp", "query_gold", "get_lineage"},
    "knowledge": {"search_documents", "get_document"},
    "actions": {"create_credit_request"},
}
NAMES = {f"{alias}-{tool}": tool for alias, tools in MCP_TOOLS.items() for tool in tools}


@asynccontextmanager
async def gateway_session(base_url: str, key: str, authorization: str):
    """Pass an already authenticated user's bearer JWT to each MCP upstream."""
    verify(authorization)
    headers = traced_headers({
        "x-litellm-api-key": f"Bearer {key}",
        **{f"x-mcp-{alias}-authorization": authorization for alias in MCP_TOOLS},
    })
    async with httpx.AsyncClient(headers=headers, timeout=60) as client:
        async with streamable_http_client(
            f"{base_url.rstrip('/')}/mcp", http_client=client
        ) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session


def visible_tools(tools, role):
    """Filter tools before sending schemas to the LLM. Dispatch must still authorize each call."""
    return [tool for tool in tools if role in TOOL_ROLES.get(NAMES.get(tool.name), ())]
