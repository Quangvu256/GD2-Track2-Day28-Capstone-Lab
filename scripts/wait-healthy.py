"""Wait for Docker Compose services to become healthy without hanging on one-shot jobs."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def load_dotenv(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path.exists():
        return env
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def probe_http(url: str, headers: dict[str, str] | None = None, timeout: float = 3.0) -> bool:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 400
    except Exception:
        return False


def compose_ps(profiles: list[str]) -> list[dict]:
    cmd = ["docker", "compose", "-f", "compose.yml"]
    for p in profiles:
        cmd.extend(["--profile", p])
    cmd.extend(["ps", "--all", "--format", "json"])
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip() or "docker compose ps failed")
    items: list[dict] = []
    for line in res.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        parsed = json.loads(line)
        if isinstance(parsed, list):
            items.extend(parsed)
        else:
            items.append(parsed)
    return items


def check_external_probes(profiles: list[str], env: dict[str, str]) -> list[str]:
    pending: list[str] = []
    if "core" in profiles:
        qkey = env.get("QDRANT_API_KEY", os.getenv("QDRANT_API_KEY", ""))
        if not probe_http("http://127.0.0.1:28107/readyz", {"api-key": qkey}):
            pending.append("qdrant(/readyz)")
        if not probe_http("http://127.0.0.1:28108/health/liveliness"):
            pending.append("litellm(/health/liveliness)")
    if "data" in profiles:
        if not probe_http("http://127.0.0.1:28116/health"):
            pending.append("pipeline(/health)")
    if "agents" in profiles:
        if not probe_http("http://127.0.0.1:28101/health"):
            pending.append("agent-api(/health)")
    if "observability" in profiles:
        if not probe_http("http://127.0.0.1:28106/-/ready"):
            pending.append("prometheus(/-/ready)")
        if not probe_http("http://127.0.0.1:28105/api/health"):
            pending.append("grafana(/api/health)")
        if not probe_http("http://127.0.0.1:28109/api/public/health"):
            pending.append("langfuse(/api/public/health)")
    return pending


def wait_until_ready(profiles: list[str], timeout_sec: int) -> int:
    env = load_dotenv(Path(".env"))
    deadline = time.monotonic() + timeout_sec
    one_shot_services = {"register-cdc", "minio-init", "provision-keys", "airflow-init"}

    while time.monotonic() < deadline:
        items = compose_ps(profiles)
        not_ready: list[str] = []

        for item in items:
            service = item.get("Service", "")
            state = (item.get("State") or "").lower()
            health = (item.get("Health") or "").lower()
            exit_code = item.get("ExitCode", 0)

            if service in one_shot_services:
                if state == "exited" and exit_code == 0:
                    continue
                if state == "exited" and exit_code != 0:
                    print(f"ERROR: one-shot service {service} exited with code {exit_code}", file=sys.stderr)
                    return 1
                not_ready.append(f"{service}({state})")
                continue

            if state != "running":
                not_ready.append(f"{service}(state={state})")
            elif health and health != "healthy":
                not_ready.append(f"{service}(health={health})")

        not_ready.extend(check_external_probes(profiles, env))
        if not not_ready:
            print(f"All services healthy for profiles: {', '.join(profiles)}")
            return 0

        print(f"Waiting for: {', '.join(not_ready)}")
        time.sleep(5)

    print(f"Timeout after {timeout_sec}s waiting for profiles: {', '.join(profiles)}", file=sys.stderr)
    return 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--profile",
        action="append",
        dest="profiles",
        required=True,
        help="Compose profile(s) to wait on, or 'all'",
    )
    parser.add_argument("--timeout", type=int, default=300)
    args = parser.parse_args()

    profiles = args.profiles
    if "all" in profiles:
        profiles = ["core", "data", "agents", "observability"]
    elif "core" not in profiles:
        profiles = ["core", *profiles]
    return wait_until_ready(profiles, args.timeout)


if __name__ == "__main__":
    raise SystemExit(main())
