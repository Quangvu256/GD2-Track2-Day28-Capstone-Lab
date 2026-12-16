"""Offline unit tests for agent-api auth/RBAC/tracing and sandbox-runner hardening."""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "services" / "agent-api"))
sys.path.insert(0, str(ROOT / "services" / "sandbox-runner"))

import auth as agent_auth  # noqa: E402
import sandbox as sb  # noqa: E402
import tracing as agent_tracing  # noqa: E402

HAS_PYJWT = importlib.util.find_spec("jwt") is not None


class TestAgentAuthAndRBAC(unittest.TestCase):
    def test_rbac_matrix_matches_spec(self) -> None:
        # viewer restrictions
        for denied in ("read_erp", "create_credit_request", "ask_research_agent"):
            self.assertFalse(agent_auth.is_tool_allowed(denied, "viewer"))
        for allowed in (
            "describe_dataset",
            "read_crm",
            "query_gold",
            "get_lineage",
            "search_documents",
            "get_document",
            "run_python",
        ):
            self.assertTrue(agent_auth.is_tool_allowed(allowed, "viewer"))

        # analyst & admin can call all 10 tools
        for role in ("analyst", "admin"):
            for tool in agent_auth.TOOL_ROLES:
                self.assertTrue(agent_auth.is_tool_allowed(tool, role))

        # research role strictly limited to describe_dataset + knowledge tools
        self.assertTrue(agent_auth.is_tool_allowed("describe_dataset", "research"))
        self.assertTrue(agent_auth.is_tool_allowed("search_documents", "research"))
        self.assertTrue(agent_auth.is_tool_allowed("get_document", "research"))
        for denied in ("read_crm", "read_erp", "query_gold", "create_credit_request", "run_python"):
            self.assertFalse(agent_auth.is_tool_allowed(denied, "research"))

        # unknown tool always denied
        self.assertFalse(agent_auth.is_tool_allowed("drop_database", "admin"))

    def test_normalize_tool_name(self) -> None:
        self.assertEqual(agent_auth.normalize_tool_name("mcp_data-read_crm"), "read_crm")
        self.assertEqual(agent_auth.normalize_tool_name("mcp-actions__create_credit_request"), "create_credit_request")
        self.assertEqual(agent_auth.normalize_tool_name("data-read_crm"), "read_crm")
        self.assertEqual(agent_auth.normalize_tool_name("knowledge-search_documents"), "search_documents")
        self.assertEqual(agent_auth.normalize_tool_name("actions-create_credit_request"), "create_credit_request")
        self.assertEqual(agent_auth.normalize_tool_name("query_gold"), "query_gold")

    def test_credit_request_validation_and_idempotency(self) -> None:
        self.assertIsNone(
            agent_auth.validate_credit_request_args("C-1001", 250_000_000, "Tang han muc Q4")
        )
        self.assertIsNotNone(agent_auth.validate_credit_request_args("N/A", 250_000_000, "x"))
        self.assertIsNotNone(agent_auth.validate_credit_request_args("C-1001", 0, "x"))
        self.assertIsNotNone(agent_auth.validate_credit_request_args("C-1001", 6_000_000_000, "x"))
        self.assertIsNotNone(agent_auth.validate_credit_request_args("C-1001", 100_000, "   "))

        k1 = agent_auth.make_idempotency_key("analyst:t1", "C-1001", 100_000_000, "Mo rong")
        k2 = agent_auth.make_idempotency_key("analyst:t1", "C-1001", 100_000_000, "Mo rong")
        k3 = agent_auth.make_idempotency_key("analyst:t1", "C-1001", 200_000_000, "Mo rong")
        self.assertEqual(k1, k2)
        self.assertNotEqual(k1, k3)
        self.assertTrue(8 <= len(k1) <= 80)

    @unittest.skipUnless(HAS_PYJWT, "PyJWT not installed in local host Python")
    def test_jwt_hs256_strict_verify(self) -> None:
        import jwt

        secret = "0123456789abcdef0123456789abcdef"
        tok = agent_auth.issue_token("analyst", "analyst", secret=secret, ttl_seconds=120)
        claims = agent_auth.verify_token(tok, secret=secret)
        self.assertEqual(claims["sub"], "analyst")
        self.assertEqual(claims["role"], "analyst")

        # alg=none must be rejected
        none_tok = jwt.encode(
            {"iss": "vin-day28", "sub": "admin", "role": "admin", "exp": 9999999999},
            "",
            algorithm="none",
        )
        with self.assertRaises(agent_auth.AuthError):
            agent_auth.verify_token(none_tok, secret=secret)


class TestTracingHelpers(unittest.TestCase):
    def test_redact_secrets_and_traceparent(self) -> None:
        fake_sk = "sk-" + "or-v1-1234567890abcdef"
        fake_lf_pk = "pk-" + "lf-1234567890abcdef"
        fake_lf_sk = "sk-" + "lf-1234567890abcdef"
        raw = f"Authorization: Bearer abc.def.ghi {fake_sk} {fake_lf_pk} {fake_lf_sk} password=mysecretpass"
        redacted = agent_tracing.redact_secrets(raw)
        self.assertNotIn("abc.def.ghi", redacted)
        self.assertNotIn("1234567890abcdef", redacted)
        self.assertNotIn("mysecretpass", redacted)

        tp = agent_tracing.make_traceparent()
        self.assertRegex(tp, r"^00-[0-9a-f]{32}-[0-9a-f]{16}-01$")


class TestSandboxHardening(unittest.TestCase):
    def test_validate_code_bounds(self) -> None:
        with self.assertRaises(ValueError):
            sb.validate_code("   ")
        with self.assertRaises(ValueError):
            sb.validate_code("a" * (sb.MAX_CODE_CHARS + 1))
        self.assertEqual(sb.validate_code("print(1)"), "print(1)")

    def test_build_container_kwargs_security_flags(self) -> None:
        kw = sb.build_container_kwargs("print(1+1)", image="python:3.12-slim", runtime="runc")
        self.assertEqual(kw["command"], ["python", "-I", "-c", "print(1+1)"])
        self.assertEqual(kw["network_mode"], "none")
        self.assertTrue(kw["network_disabled"])
        self.assertTrue(kw["read_only"])
        self.assertEqual(kw["cap_drop"], ["ALL"])
        self.assertIn("no-new-privileges:true", kw["security_opt"])
        self.assertEqual(kw["user"], "65534:65534")
        self.assertIn("noexec", kw["tmpfs"]["/tmp"])
        self.assertEqual(kw["runtime"], "runc")

    def test_detect_runtime_fallback(self) -> None:
        class _FakeClient:
            def __init__(self, runtimes: dict) -> None:
                self._runtimes = runtimes

            def info(self) -> dict:
                return {"Runtimes": self._runtimes}

        self.assertEqual(sb.detect_runtime(_FakeClient({"runc": {}, "runsc": {}})), "runsc")
        self.assertEqual(sb.detect_runtime(_FakeClient({"runc": {}})), "runc")


class TestDataContractsYaml(unittest.TestCase):
    def test_silver_contracts_structure_and_null_guards(self) -> None:
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML not installed in host Python")
        contract_path = ROOT / "data" / "contracts" / "silver_contracts.yaml"
        spec = yaml.safe_load(contract_path.read_text(encoding="utf-8"))
        checks = spec.get("checks") or []
        self.assertGreaterEqual(len(checks), 20)
        for chk in checks:
            self.assertIn("name", chk)
            self.assertIn("table", chk)
            self.assertTrue(isinstance(chk.get("sql"), str) and "SELECT" in chk["sql"].upper())
            if "NOT IN" in chk["sql"]:
                self.assertIn("IS NULL", chk["sql"], f"{chk['name']} must guard NULL before NOT IN")


if __name__ == "__main__":
    unittest.main()
