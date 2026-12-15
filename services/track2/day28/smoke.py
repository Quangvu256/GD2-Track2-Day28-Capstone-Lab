"""Exercise the Track 2 service boundaries without provider LLM spend."""
import asyncio
import os
from pathlib import Path

import httpx

from day28.auth import issue
from day28.gateway import NAMES, gateway_session, visible_tools


async def main():
    url = os.environ["LITELLM_URL"]
    key = Path("/keys/agent-api").read_text(encoding="ascii").strip()
    async with httpx.AsyncClient(timeout=60) as http:
        response = await http.post(
            f"{url}/v1/embeddings",
            headers={"Authorization": f"Bearer {key}"},
            json={"model": "embed", "input": "query: Hạn mức tín dụng"},
        )
        response.raise_for_status()
        assert len(response.json()["data"][0]["embedding"]) == 384
        card = await http.get("http://research-agent:28111/.well-known/agent-card.json")
        card.raise_for_status()
        assert card.json()["name"] == "research-agent" and card.json()["skills"]
        unauthorized = await http.post("http://research-agent:28111/", json={})
        assert unauthorized.status_code == 401
        for host, port in (("mcp-data", 28112), ("mcp-knowledge", 28113), ("mcp-actions", 28114)):
            unauthorized = await http.post(f"http://{host}:{port}/mcp", json={})
            assert unauthorized.status_code == 401, host

    jwt = issue("track2-smoke", "viewer", ttl=300)
    async with gateway_session(url, key, f"Bearer {jwt}") as session:
        tools = (await session.list_tools()).tools
        assert {tool.name for tool in tools} == NAMES.keys(), [tool.name for tool in tools]
        visible = {tool.name for tool in visible_tools(tools, "viewer")}
        assert "data-read_erp" not in visible and "actions-create_credit_request" not in visible
        result = await session.call_tool("data-describe_dataset", {})
        assert not result.isError, result.content
        denied = await session.call_tool("data-read_erp", {})
        assert denied.isError, "Viewer ERP call must be denied by upstream MCP"

    print("PASS: embed 384d, gateway JWT forwarding, 8 MCP tools, viewer RBAC, A2A card and bearer gate")


if __name__ == "__main__":
    asyncio.run(main())
