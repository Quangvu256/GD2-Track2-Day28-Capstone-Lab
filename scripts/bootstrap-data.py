"""Idempotent post-up data bootstrap: runs initial CDC + Docs pipeline steps so Gold & Qdrant are ready."""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PIPELINE_URL = os.getenv("PIPELINE_URL", "http://127.0.0.1:28116").rstrip("/")


def _load_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        values[k.strip()] = v.strip()
    return values


def _req(method: str, path: str, token: str, body: dict | None = None, timeout: int = 120) -> dict:
    data = json.dumps(body or {}).encode("utf-8") if method == "POST" else None
    headers = {"Authorization": f"Bearer {token}"}
    if method == "POST":
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{PIPELINE_URL}{path}", data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw else {}


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    env = _load_env_file(root / ".env")
    token = os.getenv("PIPELINE_TOKEN") or env.get("PIPELINE_TOKEN", "dev_pipeline_token")

    pub = _req("GET", "/publication", token, timeout=15)
    has_gold = pub.get("gold_version") is not None

    # Wait up to 60s for Debezium initial snapshot if Gold hasn't been published yet
    bronze_changed = False
    deadline = time.time() + (60 if not has_gold else 1)
    while True:
        res = _req("POST", "/steps/bronze", token, {"airflow_run_id": "bootstrap-cdc"})
        bronze_changed = bool(res.get("changed", False))
        if bronze_changed or time.time() >= deadline:
            break
        time.sleep(3)

    if bronze_changed or not has_gold:
        for step in ("silver", "contract", "gold", "publish"):
            out = _req("POST", f"/steps/{step}", token, {"airflow_run_id": "bootstrap-cdc"})
            print(f"[bootstrap] {step}: {out}")
    else:
        print(f"[bootstrap] CDC unchanged and Gold v{pub.get('gold_version')} already published.")

    docs_res = _req("POST", "/steps/docs_bronze", token, {"airflow_run_id": "bootstrap-docs"})
    if docs_res.get("changed", False):
        for step in ("docs_silver", "docs_contract", "docs_embed"):
            out = _req("POST", f"/steps/{step}", token, {"airflow_run_id": "bootstrap-docs"})
            print(f"[bootstrap] {step}: {out}")
    else:
        print("[bootstrap] Docs unchanged and Qdrant ready.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except urllib.error.HTTPError as exc:
        print(f"Bootstrap failed HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')}", file=sys.stderr)
        raise SystemExit(1)
