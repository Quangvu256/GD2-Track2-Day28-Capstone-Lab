from contextlib import contextmanager

from langfuse import get_client, propagate_attributes
from opentelemetry.propagate import inject
from prometheus_client import Counter, Histogram

chats = Counter("day28_agent_chats_total", "Agent chat outcomes", ["outcome"])
chat_seconds = Histogram(
    "day28_agent_chat_seconds", "Agent chat duration",
    buckets=(0.1, 0.5, 1, 2, 5, 10, 15, 20, 30, 60, 120),
)
tool_calls = Counter("day28_agent_tool_calls_total", "Agent tool attempts", ["tool"])
tool_denied = Counter("day28_agent_tool_denied_total", "Denied tool attempts", ["tool", "role"])
for outcome in ("ok", "error"):
    chats.labels(outcome)


@contextmanager
def chat_trace(subject: str, thread_id: str):
    """Wrap one chat or resume turn. Record business failures by raising within the context."""
    with chat_seconds.time(), get_client().start_as_current_observation(
        name="agent-chat", as_type="span"
    ):
        with propagate_attributes(user_id=subject, session_id=f"{subject}:{thread_id}"):
            try:
                with get_client().start_as_current_observation(name="CHAT", as_type="span"):
                    yield
            except Exception:
                chats.labels("error").inc()
                raise
            else:
                chats.labels("ok").inc()


@contextmanager
def tool_trace(tool: str, role: str):
    """Wrap RBAC and tool dispatch in agent-api so denied calls get a span too."""
    tool_calls.labels(tool).inc()
    with get_client().start_as_current_observation(name=f"TOOL {tool}", as_type="tool"):
        try:
            yield
        except PermissionError:
            tool_denied.labels(tool, role).inc()
            raise


def traced_headers(headers: dict[str, str]) -> dict[str, str]:
    result = dict(headers)
    inject(result)
    return result
