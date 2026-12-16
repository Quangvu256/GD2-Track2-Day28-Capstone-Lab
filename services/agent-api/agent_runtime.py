"""LangChain/LangGraph agent runtime with Postgres checkpointing and HITL interrupt."""

from __future__ import annotations

import json
from typing import Any, Callable

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import StructuredTool
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field

from auth import (
    is_tool_allowed,
    make_idempotency_key,
    normalize_tool_name,
    validate_credit_request_args,
)
from clients import McpGatewayClient, ResearchA2AClient, SandboxClient
from config import Settings
from metrics import AGENT_TOOL_DENIED_TOTAL
from prompts import SYSTEM_PROMPT
from tracing import TraceSession, redact_secrets


class _DescribeDatasetInput(BaseModel):
    name: str | None = Field(default=None, description="Optional dataset/table name")


class _ReadCrmInput(BaseModel):
    account_id: str | None = Field(default=None, description="Customer ID e.g. C-1001")
    region: str | None = Field(default=None, description="Region filter")
    segment: str | None = Field(default=None, description="Segment: sme|mid|enterprise")
    limit: int = Field(default=20, ge=1, le=100)


class _ReadErpInput(BaseModel):
    account_id: str | None = Field(default=None, description="Customer ID e.g. C-1001")
    kind: str = Field(default="orders", description="orders or credit_requests")
    status: str | None = Field(default=None, description="Optional status filter")
    limit: int = Field(default=20, ge=1, le=100)


class _QueryGoldInput(BaseModel):
    view: str = Field(default="account_facts", description="account_facts or region_summary")
    account_id: str | None = Field(default=None, description="Optional customer ID")


class _GetLineageInput(BaseModel):
    limit: int = Field(default=10, ge=1, le=100)


class _SearchDocumentsInput(BaseModel):
    query: str = Field(description="Search query in Vietnamese or English")
    top_k: int = Field(default=4, ge=1, le=20)
    category: str | None = Field(default=None, description="Optional category filter")


class _GetDocumentInput(BaseModel):
    doc_id: str = Field(description="Document ID e.g. DOC-CREDIT-01")


class _CreateCreditRequestInput(BaseModel):
    account_id: str = Field(description="Customer ID in C-<number> format")
    requested_vnd: int = Field(description="Requested credit limit in VND (> 0, <= 5_000_000_000)")
    reason: str = Field(description="Business justification for credit limit change")


class _RunPythonInput(BaseModel):
    code: str = Field(description="Self-contained Python code to run in isolated sandbox")


class _AskResearchAgentInput(BaseModel):
    question: str = Field(description="Policy research question to delegate to research-agent via A2A")


TOOL_SCHEMAS: dict[str, tuple[type[BaseModel], str]] = {
    "describe_dataset": (_DescribeDatasetInput, "Mô tả schema các dataset trong hệ thống."),
    "read_crm": (_ReadCrmInput, "Đọc thông tin hồ sơ và hạn mức tín dụng hiện tại của khách hàng từ CRM gốc (crm.accounts). Dùng công cụ này khi hỏi hạn mức/thông tin khách hàng."),
    "read_erp": (_ReadErpInput, "Đọc đơn hàng (orders) hoặc yêu cầu hạn mức (credit_requests) từ ERP. Chỉ analyst/admin."),
    "query_gold": (_QueryGoldInput, "Truy vấn bảng Gold (account_facts hoặc region_summary), luôn trả kèm gold_version. Khi người dùng hỏi về phiên bản Gold hoặc nguồn gốc dữ liệu, PHẢI gọi thêm get_lineage."),
    "get_lineage": (_GetLineageInput, "Xem lịch sử OpenLineage và phiên bản Gold đã công bố."),
    "search_documents": (_SearchDocumentsInput, "Tìm kiếm tài liệu chính sách nội bộ theo ngữ nghĩa (đã lọc theo vai trò)."),
    "get_document": (_GetDocumentInput, "Đọc toàn văn một tài liệu chính sách theo doc_id."),
    "create_credit_request": (_CreateCreditRequestInput, "Tạo yêu cầu nâng hạn mức tín dụng (cần người duyệt analyst/admin)."),
    "run_python": (_RunPythonInput, "Chạy mã Python trong sandbox cô lập không mạng để tính toán chính xác."),
    "ask_research_agent": (_AskResearchAgentInput, "Nhờ research-agent (A2A) tìm kiếm và tổng hợp chính sách nội bộ. Chỉ analyst/admin."),
}


def _create_react_executor(model: Any, tools: list[Any], checkpointer: Any) -> Any:
    """Use LangChain create_agent when available, falling back cleanly to LangGraph create_react_agent."""
    try:
        from langchain.agents import create_agent

        return create_agent(
            model=model,
            tools=tools,
            system_prompt=SYSTEM_PROMPT,
            checkpointer=checkpointer,
        )
    except Exception:
        from langgraph.prebuilt import create_react_agent

        return create_react_agent(
            model=model,
            tools=tools,
            prompt=SYSTEM_PROMPT,
            checkpointer=checkpointer,
        )


class AgentRuntime:
    """Manages Postgres checkpointer, tool execution, and chat/resume invocations."""

    def __init__(
        self,
        settings: Settings,
        mcp_client: McpGatewayClient,
        sandbox_client: SandboxClient,
        a2a_client: ResearchA2AClient,
    ) -> None:
        self.settings = settings
        self.mcp_client = mcp_client
        self.sandbox_client = sandbox_client
        self.a2a_client = a2a_client
        self._pool = None
        self.checkpointer = self._init_checkpointer()

    def _init_checkpointer(self) -> Any:
        if not self.settings.agent_db_url:
            if self.settings.allow_memory_checkpointer:
                return MemorySaver()
            raise RuntimeError("AGENT_DB_URL is required for Postgres checkpointer")
        try:
            from langgraph.checkpoint.postgres import PostgresSaver
            from psycopg.rows import dict_row
            from psycopg_pool import ConnectionPool

            self._pool = ConnectionPool(
                conninfo=self.settings.agent_db_url,
                max_size=10,
                kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
            )
            saver = PostgresSaver(self._pool)
            saver.setup()
            return saver
        except Exception:
            if self.settings.allow_memory_checkpointer:
                return MemorySaver()
            raise

    def close(self) -> None:
        if self._pool is not None:
            self._pool.close()

    def execute_direct_tool(
        self,
        tool_name: str,
        args: dict[str, Any],
        user_jwt: str,
        role: str,
        thread_key: str = "direct:0",
        traceparent: str | None = None,
    ) -> Any:
        """Execute a tool directly for POST /tools/call verification."""
        short = normalize_tool_name(tool_name)
        if short == "run_python":
            return self.sandbox_client.run(str(args.get("code", "")))
        if short == "ask_research_agent":
            return self.a2a_client.ask(str(args.get("question", "")), traceparent=traceparent)
        if short == "create_credit_request":
            err = validate_credit_request_args(
                args.get("account_id"), args.get("requested_vnd"), args.get("reason")
            )
            if err:
                raise ValueError(err)
            call_args = dict(args)
            call_args.setdefault(
                "idempotency_key",
                make_idempotency_key(
                    thread_key,
                    str(args["account_id"]),
                    int(args["requested_vnd"]),
                    str(args["reason"]),
                ),
            )
            return self.mcp_client.call_tool(
                short, call_args, user_jwt=user_jwt, role=role, traceparent=traceparent
            )
        return self.mcp_client.call_tool(
            short, args, user_jwt=user_jwt, role=role, traceparent=traceparent
        )

    def _build_tools_for_turn(
        self,
        role: str,
        user_jwt: str,
        thread_key: str,
        trace_session: TraceSession,
        called_tools: list[str],
        denied_tools: list[str],
    ) -> list[StructuredTool]:
        # Pre-warm gateway schema cache opportunistically so raw names are known.
        try:
            self.mcp_client.list_tools(role=role, user_jwt=user_jwt, traceparent=trace_session.traceparent)
        except Exception:
            pass

        tools: list[StructuredTool] = []
        for short_name, (schema_cls, description) in TOOL_SCHEMAS.items():
            tools.append(
                self._make_single_tool(
                    short_name=short_name,
                    schema_cls=schema_cls,
                    description=description,
                    role=role,
                    user_jwt=user_jwt,
                    thread_key=thread_key,
                    trace_session=trace_session,
                    called_tools=called_tools,
                    denied_tools=denied_tools,
                )
            )
        return tools

    def _make_single_tool(
        self,
        short_name: str,
        schema_cls: type[BaseModel],
        description: str,
        role: str,
        user_jwt: str,
        thread_key: str,
        trace_session: TraceSession,
        called_tools: list[str],
        denied_tools: list[str],
    ) -> StructuredTool:
        def _run(**kwargs: Any) -> str:
            if not is_tool_allowed(short_name, role):
                AGENT_TOOL_DENIED_TOTAL.labels(tool=short_name, role=role).inc()
                if short_name not in denied_tools:
                    denied_tools.append(short_name)
                return f"TỪ CHỐI: vai trò '{role}' không có quyền gọi công cụ '{short_name}'."

            if short_name == "create_credit_request":
                err = validate_credit_request_args(
                    kwargs.get("account_id"),
                    kwargs.get("requested_vnd"),
                    kwargs.get("reason"),
                )
                if err:
                    return f"THAM SỐ KHÔNG HỢP LỆ: {err}"

                account_id = str(kwargs["account_id"]).strip()
                requested_vnd = int(kwargs["requested_vnd"])
                reason = str(kwargs["reason"]).strip()

                decision = interrupt(
                    {
                        "action": "create_credit_request",
                        "account_id": account_id,
                        "requested_vnd": requested_vnd,
                        "reason": reason,
                        "message": f"Yêu cầu duyệt nâng hạn mức {requested_vnd:,} VND cho {account_id} ({reason})",
                    }
                )
                approved = bool(decision.get("approved")) if isinstance(decision, dict) else bool(decision)
                if not approved:
                    return "Người duyệt đã từ chối yêu cầu nâng hạn mức; không có bản ghi nào được tạo."

                idem_key = make_idempotency_key(thread_key, account_id, requested_vnd, reason)
                called_tools.append(short_name)
                with trace_session.span(
                    f"tool:{short_name}",
                    input_data={"account_id": account_id, "requested_vnd": requested_vnd},
                ):
                    try:
                        res = self.mcp_client.call_tool(
                            short_name,
                            {
                                "account_id": account_id,
                                "requested_vnd": requested_vnd,
                                "reason": reason,
                                "idempotency_key": idem_key,
                            },
                            user_jwt=user_jwt,
                            role=role,
                            traceparent=trace_session.traceparent,
                        )
                        return json.dumps(res, ensure_ascii=False)
                    except Exception as exc:
                        return f"LỖI CÔNG CỤ {short_name}: {redact_secrets(str(exc))}"

            called_tools.append(short_name)
            with trace_session.span(f"tool:{short_name}", input_data=kwargs):
                try:
                    if short_name == "run_python":
                        res = self.sandbox_client.run(str(kwargs.get("code", "")))
                    elif short_name == "ask_research_agent":
                        res = self.a2a_client.ask(
                            str(kwargs.get("question", "")),
                            traceparent=trace_session.traceparent,
                        )
                    else:
                        clean_args = {k: v for k, v in kwargs.items() if v is not None}
                        res = self.mcp_client.call_tool(
                            short_name,
                            clean_args,
                            user_jwt=user_jwt,
                            role=role,
                            traceparent=trace_session.traceparent,
                        )
                    return json.dumps(res, ensure_ascii=False)
                except PermissionError as exc:
                    AGENT_TOOL_DENIED_TOTAL.labels(tool=short_name, role=role).inc()
                    if short_name not in denied_tools:
                        denied_tools.append(short_name)
                    return f"TỪ CHỐI: {redact_secrets(str(exc))}"
                except Exception as exc:
                    return f"LỖI CÔNG CỤ {short_name}: {redact_secrets(str(exc))}"

        return StructuredTool.from_function(
            func=_run,
            name=short_name,
            description=description,
            args_schema=schema_cls,
        )

    def _run_graph(
        self,
        payload: Any,
        thread_key: str,
        user_claims: dict[str, Any],
        user_jwt: str,
        trace_session: TraceSession,
    ) -> dict[str, Any]:
        role = str(user_claims["role"])
        called_tools: list[str] = []
        denied_tools: list[str] = []

        tools = self._build_tools_for_turn(
            role=role,
            user_jwt=user_jwt,
            thread_key=thread_key,
            trace_session=trace_session,
            called_tools=called_tools,
            denied_tools=denied_tools,
        )
        llm = ChatOpenAI(
            base_url=f"{self.settings.litellm_url}/v1",
            api_key=self.settings.litellm_agent_key or "dummy",
            model=self.settings.llm_model_alias,
            temperature=0,
            max_tokens=self.settings.llm_max_tokens,
            default_headers={"traceparent": trace_session.traceparent},
        )
        executor = _create_react_executor(llm, tools, self.checkpointer)
        config = {"configurable": {"thread_id": thread_key}}

        with trace_session.span("CHAT", input_data={"thread_key": thread_key}):
            result = executor.invoke(payload, config=config)

            interrupts = result.get("__interrupt__") if isinstance(result, dict) else None
            state = None
            if not interrupts:
                try:
                    state = executor.get_state(config)
                    state_intrs = list(getattr(state, "interrupts", None) or ())
                    for task in getattr(state, "tasks", None) or ():
                        state_intrs.extend(getattr(task, "interrupts", None) or ())
                    if state_intrs:
                        interrupts = state_intrs
                except Exception:
                    state = None
            if interrupts:
                first = interrupts[0]
                value = getattr(first, "value", first)
                return {
                    "status": "approval_required",
                    "answer": value.get("message", "Cần người có quyền phê duyệt trước khi thực hiện."),
                    "tool_calls": self._dedupe_preserve(called_tools),
                    "denied_tools": self._dedupe_preserve(denied_tools),
                    "interrupt": value if isinstance(value, dict) else {"message": str(value)},
                }

            answer = self._extract_last_ai_text(result)
            if not answer.strip():
                has_pending = bool(getattr(state, "next", None)) if state is not None else False
                if not has_pending:
                    # Recovery pass only when graph has genuinely finished without pending tool calls
                    retry_res = executor.invoke(
                        {
                            "messages": [
                                HumanMessage(
                                    content="Hãy tổng hợp ngay câu trả lời cuối cùng bằng tiếng Việt từ các dữ liệu công cụ đã có."
                                )
                            ]
                        },
                        config=config,
                    )
                    answer = self._extract_last_ai_text(retry_res)

        return {
            "status": "done",
            "answer": answer.strip() or "Xin lỗi, mô hình không tạo được câu trả lời.",
            "tool_calls": self._dedupe_preserve(called_tools),
            "denied_tools": self._dedupe_preserve(denied_tools),
        }

    def chat(
        self,
        message: str,
        thread_id: str,
        user_claims: dict[str, Any],
        user_jwt: str,
        trace_session: TraceSession,
    ) -> dict[str, Any]:
        thread_key = f"{user_claims['sub']}:{thread_id}"
        return self._run_graph(
            payload={"messages": [HumanMessage(content=message)]},
            thread_key=thread_key,
            user_claims=user_claims,
            user_jwt=user_jwt,
            trace_session=trace_session,
        )

    def resume(
        self,
        thread_id: str,
        approve: bool,
        user_claims: dict[str, Any],
        user_jwt: str,
        trace_session: TraceSession,
    ) -> dict[str, Any]:
        thread_key = f"{user_claims['sub']}:{thread_id}"
        return self._run_graph(
            payload=Command(resume={"approved": approve, "by": user_claims["sub"]}),
            thread_key=thread_key,
            user_claims=user_claims,
            user_jwt=user_jwt,
            trace_session=trace_session,
        )

    def get_thread_state(self, thread_key: str) -> dict[str, Any] | None:
        config = {"configurable": {"thread_id": thread_key}}
        tup = self.checkpointer.get_tuple(config)
        if tup is None:
            return None
        checkpoint = tup.checkpoint or {}
        channel_values = checkpoint.get("channel_values") or {}
        messages = channel_values.get("messages") or []
        serialized = []
        for msg in messages[-6:]:
            role_name = getattr(msg, "type", msg.__class__.__name__)
            content = getattr(msg, "content", "")
            serialized.append({"role": str(role_name), "content": str(content)[:500]})
        return {
            "messages": len(messages),
            "checkpoint_id": str(checkpoint.get("id", "")),
            "last": serialized,
        }

    @staticmethod
    def _extract_last_ai_text(result: Any) -> str:
        if not isinstance(result, dict):
            return ""
        messages = result.get("messages") or []
        for msg in reversed(messages):
            if isinstance(msg, AIMessage) or getattr(msg, "type", "") == "ai":
                content = getattr(msg, "content", "")
                if isinstance(content, list):
                    parts = [
                        p.get("text", "")
                        for p in content
                        if isinstance(p, dict) and p.get("type") == "text"
                    ]
                    text = "\n".join(p for p in parts if p)
                else:
                    text = str(content)
                if text.strip():
                    return text
        return ""

    @staticmethod
    def _dedupe_preserve(items: list[str]) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for item in items:
            if item not in seen:
                seen.add(item)
                out.append(item)
        return out
