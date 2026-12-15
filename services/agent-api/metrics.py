"""Prometheus metrics required for agent-api."""

from __future__ import annotations

from prometheus_client import Counter, Histogram

AGENT_CHATS_TOTAL = Counter(
    "day28_agent_chats_total",
    "Total chat requests handled by agent-api",
    ["outcome"],
)

AGENT_CHAT_SECONDS = Histogram(
    "day28_agent_chat_seconds",
    "End-to-end latency of chat/resume requests in seconds",
    buckets=(0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 20.0, 40.0, 60.0),
)

AGENT_TOOL_DENIED_TOTAL = Counter(
    "day28_agent_tool_denied_total",
    "Total tool invocations denied by RBAC",
    ["tool", "role"],
)
