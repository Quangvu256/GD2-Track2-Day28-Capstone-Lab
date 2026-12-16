"""Checkpoint verifier (CP1-CP7) and repository secret scanner."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

SECRET_PATTERNS = [
    ("openrouter_key", re.compile(r"sk-or-v1-[A-Za-z0-9]{12,}")),
    ("openai_or_sk_key", re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}\b")),
    ("private_key", re.compile(r"BEGIN (?:RSA|EC|OPENSSH|DSA)? ?PRIVATE KEY")),
    (
        "hardcoded_password",
        re.compile(r"""password\s*=\s*['"][^${\s'"]{8,}['"]""", re.IGNORECASE),
    ),
]

IGNORE_DIRS = {".git", "volumes", "models", ".venv", "__pycache__", "node_modules"}
IGNORE_FILES = {".env", ".llm.env", ".openrouter.env"}


def scan_secrets(root: Path) -> list[str]:
    findings: list[str] = []
    for path in root.rglob("*"):
        if path.is_dir():
            continue
        if any(part in IGNORE_DIRS for part in path.parts):
            continue
        if path.name in IGNORE_FILES or (path.suffix == ".env" and path.name != ".env.example"):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            for label, pat in SECRET_PATTERNS:
                if pat.search(line):
                    findings.append(f"{path}:{lineno} [{label}]")
    return findings


def probe(url: str, timeout: float = 3.0) -> tuple[bool, int]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return True, resp.status
    except Exception as exc:
        code = getattr(exc, "code", 0)
        return False, int(code)


def check_cp1() -> list[str]:
    errs: list[str] = []
    for svc, url in [
        ("litellm", "http://127.0.0.1:28108/health/liveliness"),
        ("minio", "http://127.0.0.1:28103/minio/health/live"),
    ]:
        ok, code = probe(url)
        if not ok:
            errs.append(f"CP1 {svc} probe failed ({url} -> {code})")
    return errs


def check_cp2() -> list[str]:
    ok, code = probe("http://127.0.0.1:28115/connectors")
    return [] if ok else [f"CP2 debezium connect failed (HTTP {code})"]


def check_cp3() -> list[str]:
    errs: list[str] = []
    for name, url in [
        ("airflow", "http://127.0.0.1:28102/health"),
        ("pipeline", "http://127.0.0.1:28116/health"),
    ]:
        ok, code = probe(url)
        if not ok:
            errs.append(f"CP3 {name} probe failed (HTTP {code})")
    return errs


def check_cp4() -> list[str]:
    errs: list[str] = []
    for name, url in [
        ("mcp-data", "http://127.0.0.1:28112/health"),
        ("mcp-knowledge", "http://127.0.0.1:28113/health"),
        ("mcp-actions", "http://127.0.0.1:28114/health"),
        ("research-agent-card", "http://127.0.0.1:28111/.well-known/agent-card.json"),
    ]:
        ok, code = probe(url)
        if not ok:
            errs.append(f"CP4 {name} probe failed (HTTP {code})")
    return errs


def check_cp5() -> list[str]:
    ok, code = probe("http://127.0.0.1:28101/health")
    return [] if ok else [f"CP5 agent-api probe failed (HTTP {code})"]


def check_cp6() -> list[str]:
    errs: list[str] = []
    for name, url in [
        ("prometheus", "http://127.0.0.1:28106/-/ready"),
        ("grafana", "http://127.0.0.1:28105/api/health"),
        ("langfuse", "http://127.0.0.1:28109/api/public/health"),
    ]:
        ok, code = probe(url)
        if not ok:
            errs.append(f"CP6 {name} probe failed (HTTP {code})")
    try:
        with urllib.request.urlopen("http://127.0.0.1:28106/api/v1/targets", timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        active = (data.get("data") or {}).get("activeTargets") or []
        if len(active) < 10:
            errs.append(f"CP6 prometheus active targets < 10 (got {len(active)})")
        down = [t.get("labels", {}).get("job", "?") for t in active if t.get("health") != "up"]
        if down:
            errs.append(f"CP6 prometheus targets down: {', '.join(down)}")
    except Exception as exc:
        errs.append(f"CP6 prometheus targets query failed: {exc}")
    return errs


def check_cp7(root: Path) -> list[str]:
    errs = scan_secrets(root)
    if not (root / "submission" / "REPORT.md").exists():
        errs.append("CP7 missing submission/REPORT.md")
    res = subprocess.run(
        ["git", "status", "--porcelain"], capture_output=True, text=True, check=False
    )
    for line in res.stdout.splitlines():
        path_part = line[3:].strip() if len(line) > 3 else line.strip()
        if path_part in {".env", ".llm.env", ".openrouter.env"} or path_part.startswith(".work/"):
            errs.append(f"CP7 secret file is untracked/visible to git without ignore: {path_part}")
    return errs


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--secrets", action="store_true", help="Scan workspace for leaked secrets")
    parser.add_argument("--cp", type=int, choices=range(1, 8), help="Verify single checkpoint 1..7")
    parser.add_argument("--all", action="store_true", help="Verify all checkpoints 1..7 and secrets")
    args = parser.parse_args()

    root = Path(__file__).resolve().parent.parent

    if args.secrets and not args.all and args.cp is None:
        leaks = scan_secrets(root)
        if leaks:
            print("SECRET SCAN FAILED:", file=sys.stderr)
            for item in leaks:
                print(f"  - {item}", file=sys.stderr)
            return 1
        print("Secret scan clean: 0 potential leaks found.")
        return 0

    checks = {
        1: check_cp1,
        2: check_cp2,
        3: check_cp3,
        4: check_cp4,
        5: check_cp5,
        6: check_cp6,
        7: lambda: check_cp7(root),
    }

    targets = [args.cp] if args.cp else ([1, 2, 3, 4, 5, 6, 7] if args.all else [])
    if not targets:
        parser.print_help()
        return 1

    all_errors: list[str] = []
    for cp in targets:
        errs = checks[cp]()
        if errs:
            all_errors.extend(errs)
            print(f"[FAIL] CP{cp}: {errs}")
        else:
            print(f"[PASS] CP{cp}")

    return 1 if all_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
