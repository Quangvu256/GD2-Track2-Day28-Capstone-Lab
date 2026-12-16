"""FastAPI server for sandbox-runner."""

from __future__ import annotations

import hmac
import os
import platform

import docker
from fastapi import Depends, FastAPI, Header, HTTPException, Response, status
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest
from pydantic import BaseModel, Field

from sandbox import MAX_CODE_CHARS, detect_runtime, run_code

SANDBOX_TOKEN = os.getenv("SANDBOX_TOKEN", "")
SANDBOX_IMAGE = os.getenv("SANDBOX_IMAGE", "python:3.12-slim")
SANDBOX_TIMEOUT = int(os.getenv("SANDBOX_TIMEOUT", "10"))

SANDBOX_RUNS_TOTAL = Counter(
    "day28_sandbox_runs_total",
    "Total sandbox executions by outcome",
    ["outcome"],
)

app = FastAPI(title="day28-sandbox-runner")
_docker_client = None


def get_docker_client():
    global _docker_client
    if _docker_client is None:
        _docker_client = docker.from_env()
    return _docker_client


def require_sandbox_token(authorization: str | None = Header(default=None)) -> None:
    if not SANDBOX_TOKEN:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SANDBOX_TOKEN is not configured",
        )
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token",
        )
    provided = authorization.removeprefix("Bearer ").strip()
    if not hmac.compare_digest(provided, SANDBOX_TOKEN):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid sandbox token",
        )


class RunRequest(BaseModel):
    code: str = Field(min_length=1, max_length=MAX_CODE_CHARS)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/metrics")
def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/probe", dependencies=[Depends(require_sandbox_token)])
def probe() -> dict[str, str]:
    client = get_docker_client()
    return {
        "kernel": platform.release(),
        "runtime": detect_runtime(client),
        "image": SANDBOX_IMAGE,
    }


@app.post("/run", dependencies=[Depends(require_sandbox_token)])
def execute(req: RunRequest) -> dict:
    try:
        client = get_docker_client()
        result = run_code(
            docker_client=client,
            code=req.code,
            image=SANDBOX_IMAGE,
            timeout_seconds=SANDBOX_TIMEOUT,
        )
    except ValueError as exc:
        SANDBOX_RUNS_TOTAL.labels(outcome="error").inc()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        SANDBOX_RUNS_TOTAL.labels(outcome="error").inc()
        raise HTTPException(status_code=500, detail=f"Sandbox execution error: {exc}") from exc
    SANDBOX_RUNS_TOTAL.labels(outcome=result.outcome).inc()
    return {
        "exit_code": result.exit_code,
        "timed_out": result.timed_out,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "oom_killed": result.oom_killed,
        "runtime": result.runtime,
        "seconds": result.seconds,
    }
