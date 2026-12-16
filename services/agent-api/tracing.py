"""Langfuse tracing, W3C traceparent generation, and secret redaction."""

from __future__ import annotations

import os
import re
from contextlib import contextmanager
from typing import Any, Iterator

_SECRET_PATTERNS = [
    (re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"), "[REDACTED_SK]"),
    (re.compile(r"\b(?:[ps]k-lf-|lf-[ps]k-)[A-Za-z0-9_-]{6,}\b"), "[REDACTED_LF]"),
    (
        re.compile(
            r"((?:password|secret|token|api_key|authorization)\s*[=:]\s*['\"]?)([^\s'\",;}{]+)",
            re.IGNORECASE,
        ),
        r"\1[REDACTED]",
    ),
]


def redact_secrets(text: str) -> str:
    """Scrub tokens, passwords, and API keys from logs or trace metadata."""
    cleaned = text
    for pattern, repl in _SECRET_PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    return cleaned


def make_traceparent(trace_id_hex: str | None = None, span_id_hex: str | None = None) -> str:
    """Build a valid W3C traceparent header (00-<32hex>-<16hex>-01)."""
    t_hex = (trace_id_hex or os.urandom(16).hex()).lower()
    s_hex = (span_id_hex or os.urandom(8).hex()).lower()
    if len(t_hex) != 32:
        t_hex = (t_hex + "0" * 32)[:32]
    if len(s_hex) != 16:
        s_hex = (s_hex + "0" * 16)[:16]
    return f"00-{t_hex}-{s_hex}-01"


class TraceSession:
    """Safe wrapper around Langfuse trace/span lifecycle."""

    def __init__(
        self,
        client: Any | None,
        session_id: str,
        user_id: str,
        name: str = "agent-chat",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self._client = client
        self._trace = None
        self.trace_id_hex = os.urandom(16).hex()
        self.traceparent = make_traceparent(self.trace_id_hex)

        if client is not None:
            try:
                self._trace = client.trace(
                    id=self.trace_id_hex,
                    name=name,
                    session_id=session_id,
                    user_id=user_id,
                    metadata=metadata or {},
                )
            except Exception:
                self._trace = None

    @contextmanager
    def span(
        self, name: str, input_data: Any = None, metadata: dict[str, Any] | None = None
    ) -> Iterator[Any]:
        span_obj = None
        if self._trace is not None:
            try:
                span_obj = self._trace.span(
                    name=name,
                    input=self._safe_payload(input_data),
                    metadata=metadata or {},
                )
            except Exception:
                span_obj = None
        try:
            yield span_obj
        except Exception as exc:
            if span_obj is not None:
                try:
                    span_obj.end(output={"error": redact_secrets(str(exc))}, level="ERROR")
                except Exception:
                    pass
            raise
        else:
            if span_obj is not None:
                try:
                    span_obj.end()
                except Exception:
                    pass

    def finish(self, output_data: Any = None, status: str = "done") -> None:
        if self._trace is not None:
            try:
                self._trace.update(
                    output=self._safe_payload(output_data),
                    metadata={"status": status},
                )
                if self._client is not None:
                    self._client.flush()
            except Exception:
                pass

    @staticmethod
    def _safe_payload(data: Any) -> Any:
        if isinstance(data, str):
            return redact_secrets(data)
        if isinstance(data, dict):
            return {k: TraceSession._safe_payload(v) for k, v in data.items()}
        if isinstance(data, list):
            return [TraceSession._safe_payload(v) for v in data]
        return data


def create_langfuse_client(host: str, public_key: str, secret_key: str) -> Any | None:
    if not (host and public_key and secret_key):
        return None
    try:
        from langfuse import Langfuse

        return Langfuse(host=host, public_key=public_key, secret_key=secret_key)
    except Exception:
        return None
