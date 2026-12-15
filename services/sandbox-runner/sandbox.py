"""Hardened container execution logic for sandbox-runner."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

MAX_CODE_CHARS = 8000
MAX_STDOUT_CHARS = 4000
MAX_STDERR_CHARS = 2000


@dataclass(frozen=True)
class SandboxResult:
    exit_code: int
    timed_out: bool
    stdout: str
    stderr: str
    oom_killed: bool
    runtime: str
    seconds: float
    outcome: str


def validate_code(code: str) -> str:
    """Validate that user code is non-empty and within 8000 characters."""
    if not isinstance(code, str) or not code.strip():
        raise ValueError("code must be a non-empty string")
    if len(code) > MAX_CODE_CHARS:
        raise ValueError(f"code length exceeds {MAX_CODE_CHARS} characters")
    return code


def detect_runtime(docker_client: Any) -> str:
    """Prefer gVisor runsc when registered on host; otherwise fall back to runc."""
    try:
        info = docker_client.info()
        runtimes = info.get("Runtimes") or {}
        if "runsc" in runtimes:
            return "runsc"
    except Exception:
        pass
    return "runc"


def build_container_kwargs(code: str, image: str, runtime: str) -> dict[str, Any]:
    """Construct locked-down Docker container creation parameters."""
    return {
        "image": image,
        "command": ["python", "-I", "-c", code],
        "network_mode": "none",
        "network_disabled": True,
        "read_only": True,
        "cap_drop": ["ALL"],
        "security_opt": ["no-new-privileges:true"],
        "user": "65534:65534",
        "pids_limit": 64,
        "mem_limit": "128m",
        "memswap_limit": "128m",
        "nano_cpus": 500_000_000,
        "tmpfs": {"/tmp": "rw,noexec,nosuid,size=64m"},
        "runtime": runtime,
        "detach": True,
        "stdout": True,
        "stderr": True,
    }


def _decode_logs(raw: bytes | str | None, limit: int) -> str:
    if raw is None:
        return ""
    if isinstance(raw, bytes):
        text = raw.decode("utf-8", errors="replace")
    else:
        text = str(raw)
    if len(text) > limit:
        return text[:limit] + "\n...[truncated]"
    return text


def run_code(
    docker_client: Any,
    code: str,
    image: str,
    timeout_seconds: int = 10,
    runtime: str | None = None,
) -> SandboxResult:
    """Execute untrusted Python code inside an ephemeral hardened container."""
    validate_code(code)
    chosen_runtime = runtime or detect_runtime(docker_client)
    kwargs = build_container_kwargs(code=code, image=image, runtime=chosen_runtime)

    started = time.monotonic()
    container = docker_client.containers.create(**kwargs)
    timed_out = False
    exit_code = 1
    oom_killed = False
    actual_runtime = chosen_runtime
    stdout = ""
    stderr = ""

    try:
        container.start()
        try:
            wait_res = container.wait(timeout=timeout_seconds)
            exit_code = int(wait_res.get("StatusCode", 1))
        except Exception:
            timed_out = True
            exit_code = 137
            try:
                container.kill()
            except Exception:
                pass

        try:
            container.reload()
            attrs = container.attrs or {}
            state = attrs.get("State") or {}
            oom_killed = bool(state.get("OOMKilled", False))
            host_cfg = attrs.get("HostConfig") or {}
            if host_cfg.get("Runtime"):
                actual_runtime = str(host_cfg["Runtime"])
        except Exception:
            pass

        try:
            stdout = _decode_logs(
                container.logs(stdout=True, stderr=False), MAX_STDOUT_CHARS
            )
            stderr = _decode_logs(
                container.logs(stdout=False, stderr=True), MAX_STDERR_CHARS
            )
        except Exception as exc:
            stderr = f"failed to collect sandbox logs: {exc}"[:MAX_STDERR_CHARS]
    finally:
        try:
            container.remove(force=True)
        except Exception:
            pass

    elapsed = round(time.monotonic() - started, 4)
    if timed_out:
        outcome = "timeout"
    elif exit_code == 0:
        outcome = "ok"
    else:
        outcome = "error"

    return SandboxResult(
        exit_code=exit_code,
        timed_out=timed_out,
        stdout=stdout,
        stderr=stderr,
        oom_killed=oom_killed,
        runtime=actual_runtime,
        seconds=elapsed,
        outcome=outcome,
    )
