"""Lakehouse Pipeline service: Bronze CDC, Silver, Data Contract, Gold, Publish, Docs RAG, OpenLineage."""

from __future__ import annotations

import hashlib
import io
import json
import os
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import duckdb
import httpx
import pandas as pd
import psycopg
import pyarrow as pa
import yaml
from confluent_kafka import Consumer, TopicPartition
from deltalake import DeltaTable, write_deltalake
from deltalake.exceptions import TableNotFoundError
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Response
from fastapi.responses import PlainTextResponse
from minio import Minio
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, generate_latest
from pydantic import BaseModel

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
PIPELINE_TOKEN = os.getenv("PIPELINE_TOKEN", "dev_pipeline_token")
POSTGRES_DSN = os.getenv("POSTGRES_DSN", "postgresql://ingest:dev_ingest_pw@postgres:5432/capstone")
KAFKA_BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP", "kafka:9092")
KAFKA_TOPIC_PREFIX = os.getenv("KAFKA_TOPIC_PREFIX", "vin")
MINIO_ENDPOINT = os.getenv("MINIO_ENDPOINT", "http://minio:9000").rstrip("/")
MINIO_ACCESS_KEY = os.getenv("MINIO_ACCESS_KEY", "minioadmin")
MINIO_SECRET_KEY = os.getenv("MINIO_SECRET_KEY", "dev_minio_password_change_me")
LAKE_BUCKET = os.getenv("LAKE_BUCKET", "lake")
QDRANT_URL = os.getenv("QDRANT_URL", "http://qdrant:6333").rstrip("/")
QDRANT_API_KEY = os.getenv("QDRANT_API_KEY", "")
QDRANT_COLLECTION = os.getenv("QDRANT_COLLECTION", "docs")
LITELLM_URL = os.getenv("LITELLM_URL", "http://litellm:4000").rstrip("/")
CONTRACTS_DIR = Path(os.getenv("CONTRACTS_DIR", "/app/contracts"))
SEED_DIR = Path(os.getenv("SEED_DIR", "/app/seed"))

CDC_TOPICS = [
    f"{KAFKA_TOPIC_PREFIX}.crm.accounts",
    f"{KAFKA_TOPIC_PREFIX}.erp.orders",
    f"{KAFKA_TOPIC_PREFIX}.erp.credit_requests",
]

STORAGE_OPTIONS = {
    "AWS_ENDPOINT_URL": MINIO_ENDPOINT,
    "AWS_ACCESS_KEY_ID": MINIO_ACCESS_KEY,
    "AWS_SECRET_ACCESS_KEY": MINIO_SECRET_KEY,
    "AWS_ALLOW_HTTP": "true",
    "AWS_S3_ALLOW_UNSAFE_RENAME": "true",
    "AWS_REGION": "us-east-1",
}

# Explicit PyArrow schemas so empty / tombstone-only writes never fail
BRONZE_CDC_SCHEMA = pa.schema([
    ("topic", pa.string()),
    ("partition", pa.int32()),
    ("offset_id", pa.int64()),
    ("key_id", pa.string()),
    ("op", pa.string()),
    ("after_json", pa.string()),
    ("source_ms", pa.int64()),
])

SILVER_SCHEMAS: dict[str, pa.Schema] = {
    "accounts": pa.schema([
        ("id", pa.string()),
        ("display_name", pa.string()),
        ("region", pa.string()),
        ("segment", pa.string()),
        ("status", pa.string()),
        ("credit_vnd", pa.int64()),
        ("updated_at", pa.string()),
    ]),
    "orders": pa.schema([
        ("id", pa.string()),
        ("account_id", pa.string()),
        ("amount_vnd", pa.int64()),
        ("status", pa.string()),
        ("updated_at", pa.string()),
    ]),
    "credit_requests": pa.schema([
        ("id", pa.string()),
        ("account_id", pa.string()),
        ("requested_vnd", pa.int64()),
        ("reason", pa.string()),
        ("status", pa.string()),
        ("idempotency_key", pa.string()),
        ("updated_at", pa.string()),
    ]),
    "documents": pa.schema([
        ("id", pa.string()),
        ("title", pa.string()),
        ("category", pa.string()),
        ("min_role", pa.string()),
        ("content", pa.string()),
    ]),
}

# ---------------------------------------------------------------------------
# Prometheus Metrics (names fixed by API-SPEC.md)
# ---------------------------------------------------------------------------
PIPELINE_STEPS_TOTAL = Counter(
    "day28_pipeline_steps_total",
    "Pipeline step executions",
    ["step", "outcome"],
)
PIPELINE_GOLD_VERSION = Gauge(
    "day28_pipeline_gold_version",
    "Published Gold Delta version",
)
PIPELINE_PUBLISHED_SECONDS = Gauge(
    "day28_pipeline_published_seconds",
    "Unix timestamp of last Gold publish",
)
PIPELINE_CDC_DELAY_SECONDS = Gauge(
    "day28_pipeline_cdc_delay_seconds",
    "Latest CDC event delay in seconds",
)

app = FastAPI(title="Day28 Lakehouse Pipeline", version="1.0.0")


class StepRequest(BaseModel):
    airflow_run_id: str | None = None


def verify_token(authorization: str | None = Header(default=None)) -> None:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")
    token = authorization.split(" ", 1)[1].strip()
    if token != PIPELINE_TOKEN:
        raise HTTPException(status_code=403, detail="Invalid pipeline token")


def _litellm_api_key() -> str:
    key_file = Path("/keys/pipeline")
    if key_file.is_file():
        val = key_file.read_text(encoding="utf-8").strip()
        if val:
            return val
    return os.getenv("LITELLM_API_KEY", "")


def _minio_client() -> Minio:
    endpoint = MINIO_ENDPOINT.replace("http://", "").replace("https://", "")
    secure = MINIO_ENDPOINT.startswith("https://")
    return Minio(
        endpoint,
        access_key=MINIO_ACCESS_KEY,
        secret_key=MINIO_SECRET_KEY,
        secure=secure,
    )


def _ensure_bucket(client: Minio) -> None:
    if not client.bucket_exists(LAKE_BUCKET):
        client.make_bucket(LAKE_BUCKET)


def _put_json(key: str, payload: Any) -> None:
    client = _minio_client()
    _ensure_bucket(client)
    raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    client.put_object(
        LAKE_BUCKET,
        key,
        io.BytesIO(raw),
        length=len(raw),
        content_type="application/json",
    )


def _get_json(key: str) -> Any | None:
    client = _minio_client()
    try:
        resp = client.get_object(LAKE_BUCKET, key)
        try:
            return json.loads(resp.read().decode("utf-8"))
        finally:
            resp.close()
            resp.release_conn()
    except Exception:
        return None


def _delta_uri(rel_path: str) -> str:
    return f"s3://{LAKE_BUCKET}/{rel_path.lstrip('/')}"


def _read_delta_df(rel_path: str) -> tuple[pd.DataFrame, int] | tuple[None, None]:
    uri = _delta_uri(rel_path)
    try:
        dt = DeltaTable(uri, storage_options=STORAGE_OPTIONS)
        return dt.to_pandas(), dt.version()
    except TableNotFoundError:
        return None, None


def _write_delta(rel_path: str, table: pa.Table, mode: str = "overwrite") -> int:
    uri = _delta_uri(rel_path)
    kwargs: dict[str, Any] = {
        "mode": mode,
        "storage_options": STORAGE_OPTIONS,
    }
    if mode == "overwrite":
        kwargs["schema_mode"] = "overwrite"
    write_deltalake(uri, table, **kwargs)
    return DeltaTable(uri, storage_options=STORAGE_OPTIONS).version()


def _emit_lineage(
    step: str,
    run_id: str,
    event_type: str,
    inputs: list[str],
    outputs: list[str],
    row_count: int | None = None,
    error: str | None = None,
) -> None:
    now = datetime.now(timezone.utc)
    event: dict[str, Any] = {
        "eventType": event_type,
        "eventTime": now.isoformat(),
        "run": {"runId": run_id},
        "job": {"namespace": "vin-day28", "name": f"pipeline.{step}"},
        "inputs": [{"namespace": "vin-day28", "name": name} for name in inputs],
        "outputs": [],
        "producer": "https://vinuni.local/day28/pipeline",
    }
    for name in outputs:
        out_entry: dict[str, Any] = {"namespace": "vin-day28", "name": name}
        if row_count is not None:
            out_entry["facets"] = {
                "outputStatistics": {
                    "_producer": "https://vinuni.local/day28/pipeline",
                    "_schemaURL": "https://openlineage.io/spec/facets/1-0-0/OutputStatisticsOutputDatasetFacet.json",
                    "rowCount": int(row_count),
                }
            }
        event["outputs"].append(out_entry)
    if error:
        event["run"]["facets"] = {
            "errorMessage": {
                "_producer": "https://vinuni.local/day28/pipeline",
                "_schemaURL": "https://openlineage.io/spec/facets/1-0-0/ErrorMessageRunFacet.json",
                "message": error[:1000],
                "programmingLanguage": "python",
            }
        }
    key = (
        f"lineage/{now.strftime('%Y%m%d')}/"
        f"{now.strftime('%H%M%S%f')}_{step}_{event_type}_{run_id[:8]}.json"
    )
    _put_json(key, event)


@contextmanager
def _step_lifecycle(
    step: str,
    req: StepRequest | None,
    inputs: list[str],
    outputs: list[str],
):
    run_id = (req.airflow_run_id if req and req.airflow_run_id else None) or str(uuid.uuid4())
    _emit_lineage(step, run_id, "START", inputs, outputs)
    state: dict[str, Any] = {"row_count": None}
    try:
        yield state
    except HTTPException as exc:
        outcome = "failed" if exc.status_code == 422 else "error"
        PIPELINE_STEPS_TOTAL.labels(step=step, outcome=outcome).inc()
        _emit_lineage(step, run_id, "FAIL", inputs, outputs, error=str(exc.detail))
        raise
    except Exception as exc:
        PIPELINE_STEPS_TOTAL.labels(step=step, outcome="error").inc()
        _emit_lineage(step, run_id, "FAIL", inputs, outputs, error=str(exc))
        raise HTTPException(status_code=500, detail=f"{step} failed: {exc}") from exc
    else:
        PIPELINE_STEPS_TOTAL.labels(step=step, outcome="ok").inc()
        _emit_lineage(step, run_id, "COMPLETE", inputs, outputs, row_count=state.get("row_count"))


def _extract_key_id(raw_key: bytes | None, after: dict[str, Any] | None) -> str:
    if raw_key:
        try:
            parsed = json.loads(raw_key.decode("utf-8"))
            if isinstance(parsed, dict) and "id" in parsed:
                return str(parsed["id"])
            if isinstance(parsed, dict) and "payload" in parsed and isinstance(parsed["payload"], dict):
                if "id" in parsed["payload"]:
                    return str(parsed["payload"]["id"])
            return str(parsed)
        except Exception:
            return raw_key.decode("utf-8", errors="replace")
    if isinstance(after, dict) and "id" in after:
        return str(after["id"])
    return ""


# ---------------------------------------------------------------------------
# Health & Metrics
# ---------------------------------------------------------------------------
@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/metrics")
def metrics() -> Response:
    return PlainTextResponse(generate_latest().decode("utf-8"), media_type=CONTENT_TYPE_LATEST)


# ---------------------------------------------------------------------------
# CDC Pipeline Steps
# ---------------------------------------------------------------------------
@app.post("/steps/bronze", dependencies=[Depends(verify_token)])
def step_bronze(req: StepRequest | None = None) -> dict[str, Any]:
    with _step_lifecycle("bronze", req, CDC_TOPICS, ["bronze/cdc"]) as st:
        existing_df, _ = _read_delta_df("bronze/cdc")
        max_offsets: dict[tuple[str, int], int] = {}
        if existing_df is not None and not existing_df.empty:
            grouped = existing_df.groupby(["topic", "partition"])["offset_id"].max()
            for (t, p), off in grouped.items():
                max_offsets[(str(t), int(p))] = int(off)

        consumer = Consumer({
            "bootstrap.servers": KAFKA_BOOTSTRAP,
            "group.id": f"day28-bronze-{uuid.uuid4().hex[:8]}",
            "enable.auto.commit": False,
            "auto.offset.reset": "earliest",
        })
        new_rows: list[dict[str, Any]] = []
        bad_records: list[dict[str, Any]] = []
        try:
            md = consumer.list_topics(timeout=10.0)
            for topic in CDC_TOPICS:
                t_meta = md.topics.get(topic)
                if t_meta is None or t_meta.error is not None:
                    continue
                for pid in sorted(t_meta.partitions.keys()):
                    tp = TopicPartition(topic, pid)
                    low, high = consumer.get_watermark_offsets(tp, timeout=5.0)
                    last_off = max_offsets.get((topic, pid), -1)
                    start_off = max(low, last_off + 1)
                    if start_off >= high:
                        continue
                    consumer.assign([TopicPartition(topic, pid, start_off)])
                    empty_polls = 0
                    while empty_polls < 3:
                        msg = consumer.poll(timeout=1.0)
                        if msg is None:
                            empty_polls += 1
                            continue
                        if msg.error():
                            empty_polls += 1
                            continue
                        empty_polls = 0
                        off = msg.offset()
                        raw_val = msg.value()
                        if raw_val is None:
                            # Kafka tombstone after delete
                            key_id = _extract_key_id(msg.key(), None)
                            if key_id:
                                new_rows.append({
                                    "topic": topic,
                                    "partition": int(pid),
                                    "offset_id": int(off),
                                    "key_id": key_id,
                                    "op": "tombstone",
                                    "after_json": "",
                                    "source_ms": int(msg.timestamp()[1] or time.time() * 1000),
                                })
                        else:
                            try:
                                payload = json.loads(raw_val.decode("utf-8"))
                                if not isinstance(payload, dict) or "op" not in payload:
                                    raise ValueError("Missing Debezium 'op' field")
                                op = str(payload["op"])
                                after = payload.get("after")
                                before = payload.get("before")
                                source = payload.get("source") or {}
                                source_ms = int(source.get("ts_ms") or msg.timestamp()[1] or time.time() * 1000)
                                key_id = _extract_key_id(msg.key(), after or before)
                                if not key_id:
                                    raise ValueError("Missing record key_id")
                                after_str = json.dumps(after, ensure_ascii=False) if after is not None else ""
                                new_rows.append({
                                    "topic": topic,
                                    "partition": int(pid),
                                    "offset_id": int(off),
                                    "key_id": key_id,
                                    "op": op,
                                    "after_json": after_str,
                                    "source_ms": source_ms,
                                })
                            except Exception as exc:
                                bad_records.append({
                                    "topic": topic,
                                    "partition": int(pid),
                                    "offset_id": int(off),
                                    "error": str(exc),
                                    "raw": raw_val.decode("utf-8", errors="replace")[:500],
                                })
                        if off + 1 >= high:
                            break
        finally:
            consumer.close()

        if bad_records:
            ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            _put_json(f"quarantine/bronze_bad_{ts}.json", bad_records)

        if new_rows:
            pa_tbl = pa.Table.from_pylist(new_rows, schema=BRONZE_CDC_SCHEMA)
            mode = "append" if existing_df is not None else "overwrite"
            _write_delta("bronze/cdc", pa_tbl, mode=mode)

        st["row_count"] = len(new_rows)
        return {
            "step": "bronze",
            "changed": len(new_rows) > 0,
            "rows_ingested": len(new_rows),
            "quarantined": len(bad_records),
        }


@app.post("/steps/silver", dependencies=[Depends(verify_token)])
def step_silver(req: StepRequest | None = None) -> dict[str, Any]:
    with _step_lifecycle(
        "silver",
        req,
        ["bronze/cdc"],
        ["silver/accounts", "silver/orders", "silver/credit_requests"],
    ) as st:
        bronze_df, _ = _read_delta_df("bronze/cdc")
        if bronze_df is None or bronze_df.empty:
            raise HTTPException(status_code=400, detail="bronze/cdc has no data")

        topic_map = {
            f"{KAFKA_TOPIC_PREFIX}.crm.accounts": "accounts",
            f"{KAFKA_TOPIC_PREFIX}.erp.orders": "orders",
            f"{KAFKA_TOPIC_PREFIX}.erp.credit_requests": "credit_requests",
        }
        counts: dict[str, int] = {}
        for topic, table_name in topic_map.items():
            sub = bronze_df[bronze_df["topic"] == topic].copy()
            state_rows: dict[str, dict[str, Any]] = {}
            if not sub.empty:
                sub = sub.sort_values(["source_ms", "partition", "offset_id"], kind="mergesort")
                for row in sub.itertuples(index=False):
                    key_id = str(row.key_id)
                    op = str(row.op)
                    after_raw = str(row.after_json or "")
                    if op == "d" or (op == "tombstone" and not after_raw):
                        state_rows.pop(key_id, None)
                    elif op == "tombstone":
                        # Tombstone without prior delete: ignore
                        continue
                    elif after_raw:
                        rec = json.loads(after_raw)
                        state_rows[key_id] = rec

            records = list(state_rows.values())
            for rec in records:
                if "updated_at" in rec and rec["updated_at"] is not None:
                    rec["updated_at"] = str(rec["updated_at"])
            pa_tbl = pa.Table.from_pylist(records, schema=SILVER_SCHEMAS[table_name])
            _write_delta(f"silver/{table_name}", pa_tbl, mode="overwrite")
            counts[table_name] = len(records)

        st["row_count"] = sum(counts.values())
        return {"step": "silver", "changed": True, "counts": counts}


def _run_contracts(tables: set[str], report_prefix: str) -> list[dict[str, Any]]:
    contract_file = CONTRACTS_DIR / "silver_contracts.yaml"
    spec = yaml.safe_load(contract_file.read_text(encoding="utf-8"))
    checks = [c for c in spec.get("checks", []) if c.get("table") in tables]

    con = duckdb.connect(":memory:")
    for tbl in sorted(tables):
        df, _ = _read_delta_df(f"silver/{tbl}")
        if df is None:
            raise HTTPException(status_code=400, detail=f"Missing silver/{tbl}")
        con.register(tbl, df)

    results: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for chk in checks:
        violations = int(con.execute(chk["sql"]).fetchone()[0])
        entry = {"name": chk["name"], "table": chk["table"], "violations": violations}
        results.append(entry)
        if violations > 0:
            failed.append(entry)

    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    report = {
        "timestamp": ts,
        "tables": sorted(tables),
        "passed": len(failed) == 0,
        "results": results,
    }
    _put_json(f"contracts/{report_prefix}_{ts}.json", report)
    if failed:
        _put_json(f"quarantine/{report_prefix}_violation_{ts}.json", report)
        raise HTTPException(
            status_code=422,
            detail={"message": "Data contract violated", "failed": failed},
        )
    return results


@app.post("/steps/contract", dependencies=[Depends(verify_token)])
def step_contract(req: StepRequest | None = None) -> dict[str, Any]:
    cdc_tables = {"accounts", "orders", "credit_requests"}
    with _step_lifecycle(
        "contract",
        req,
        [f"silver/{t}" for t in sorted(cdc_tables)],
        ["contracts/cdc"],
    ) as st:
        results = _run_contracts(cdc_tables, "cdc")
        st["row_count"] = len(results)
        return {"step": "contract", "changed": True, "checks_passed": len(results)}


@app.post("/steps/gold", dependencies=[Depends(verify_token)])
def step_gold(req: StepRequest | None = None) -> dict[str, Any]:
    with _step_lifecycle(
        "gold",
        req,
        ["silver/accounts", "silver/orders", "silver/credit_requests"],
        ["gold/account_facts", "gold/region_summary"],
    ) as st:
        acc_df, _ = _read_delta_df("silver/accounts")
        ord_df, _ = _read_delta_df("silver/orders")
        req_df, _ = _read_delta_df("silver/credit_requests")
        if acc_df is None or ord_df is None or req_df is None:
            raise HTTPException(status_code=400, detail="Silver tables missing")

        con = duckdb.connect(":memory:")
        con.register("accounts", acc_df)
        con.register("orders", ord_df)
        con.register("credit_requests", req_df)

        # confirmed_total_vnd includes status IN ('confirmed', 'paid') per docs/DATA-DECISIONS.md
        account_facts = con.execute("""
            WITH ord_agg AS (
                SELECT
                    account_id,
                    CAST(COUNT(*) FILTER (WHERE status IN ('confirmed', 'paid')) AS BIGINT) AS confirmed_orders_count,
                    CAST(COALESCE(SUM(CAST(amount_vnd AS BIGINT)) FILTER (WHERE status IN ('confirmed', 'paid')), 0) AS BIGINT) AS confirmed_total_vnd
                FROM orders
                GROUP BY account_id
            ),
            req_agg AS (
                SELECT
                    account_id,
                    CAST(COUNT(*) FILTER (WHERE status = 'submitted') AS BIGINT) AS open_credit_requests_count
                FROM credit_requests
                GROUP BY account_id
            )
            SELECT
                a.id AS account_id,
                a.display_name,
                a.region,
                a.segment,
                a.status,
                CAST(a.credit_vnd AS BIGINT) AS credit_vnd,
                CAST(COALESCE(o.confirmed_orders_count, 0) AS BIGINT) AS confirmed_orders_count,
                CAST(COALESCE(o.confirmed_total_vnd, 0) AS BIGINT) AS confirmed_total_vnd,
                CAST(COALESCE(r.open_credit_requests_count, 0) AS BIGINT) AS open_credit_requests_count
            FROM accounts a
            LEFT JOIN ord_agg o ON a.id = o.account_id
            LEFT JOIN req_agg r ON a.id = r.account_id
            ORDER BY a.id
        """).fetch_arrow_table()

        con.register("account_facts", account_facts)
        region_summary = con.execute("""
            SELECT
                region,
                CAST(COUNT(*) AS BIGINT) AS accounts_count,
                CAST(COALESCE(SUM(confirmed_orders_count), 0) AS BIGINT) AS confirmed_orders_count,
                CAST(COALESCE(SUM(confirmed_total_vnd), 0) AS BIGINT) AS confirmed_total_vnd
            FROM account_facts
            GROUP BY region
            ORDER BY region
        """).fetch_arrow_table()

        v_facts = _write_delta("gold/account_facts", account_facts, mode="overwrite")
        v_region = _write_delta("gold/region_summary", region_summary, mode="overwrite")
        st["row_count"] = account_facts.num_rows
        return {
            "step": "gold",
            "changed": True,
            "gold_version": v_facts,
            "region_summary_version": v_region,
            "account_rows": account_facts.num_rows,
            "region_rows": region_summary.num_rows,
        }


@app.post("/steps/publish", dependencies=[Depends(verify_token)])
def step_publish(req: StepRequest | None = None) -> dict[str, Any]:
    with _step_lifecycle(
        "publish",
        req,
        ["gold/account_facts", "gold/region_summary"],
        ["serving.account_features", "serving.region_summary", "manifests/latest.json"],
    ) as st:
        facts_df, gold_version = _read_delta_df("gold/account_facts")
        region_df, _ = _read_delta_df("gold/region_summary")
        if facts_df is None or region_df is None or gold_version is None:
            raise HTTPException(status_code=400, detail="Gold tables missing")

        bronze_df, _ = _read_delta_df("bronze/cdc")
        cdc_delay = 0.0
        if bronze_df is not None and not bronze_df.empty:
            max_ms = int(bronze_df["source_ms"].max())
            cdc_delay = max(0.0, time.time() - (max_ms / 1000.0))

        fact_params = [
            (
                str(r.account_id),
                str(r.display_name),
                str(r.region),
                str(r.segment),
                str(r.status),
                int(r.credit_vnd),
                int(r.confirmed_orders_count),
                int(r.confirmed_total_vnd),
                int(r.open_credit_requests_count),
                int(gold_version),
            )
            for r in facts_df.itertuples(index=False)
        ]
        region_params = [
            (
                str(r.region),
                int(r.accounts_count),
                int(r.confirmed_orders_count),
                int(r.confirmed_total_vnd),
                int(gold_version),
            )
            for r in region_df.itertuples(index=False)
        ]

        with psycopg.connect(POSTGRES_DSN) as conn:
            with conn.cursor() as cur:
                if fact_params:
                    cur.executemany(
                        """
                        INSERT INTO serving.account_features (
                            account_id, display_name, region, segment, status,
                            credit_vnd, confirmed_orders_count, confirmed_total_vnd,
                            open_credit_requests_count, gold_version, updated_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
                        ON CONFLICT (account_id) DO UPDATE SET
                            display_name = EXCLUDED.display_name,
                            region = EXCLUDED.region,
                            segment = EXCLUDED.segment,
                            status = EXCLUDED.status,
                            credit_vnd = EXCLUDED.credit_vnd,
                            confirmed_orders_count = EXCLUDED.confirmed_orders_count,
                            confirmed_total_vnd = EXCLUDED.confirmed_total_vnd,
                            open_credit_requests_count = EXCLUDED.open_credit_requests_count,
                            gold_version = EXCLUDED.gold_version,
                            updated_at = NOW()
                        """,
                        fact_params,
                    )
                cur.execute("DELETE FROM serving.account_features WHERE gold_version != %s", (int(gold_version),))

                if region_params:
                    cur.executemany(
                        """
                        INSERT INTO serving.region_summary (
                            region, accounts_count, confirmed_orders_count,
                            confirmed_total_vnd, gold_version, updated_at
                        ) VALUES (%s, %s, %s, %s, %s, NOW())
                        ON CONFLICT (region) DO UPDATE SET
                            accounts_count = EXCLUDED.accounts_count,
                            confirmed_orders_count = EXCLUDED.confirmed_orders_count,
                            confirmed_total_vnd = EXCLUDED.confirmed_total_vnd,
                            gold_version = EXCLUDED.gold_version,
                            updated_at = NOW()
                        """,
                        region_params,
                    )
                cur.execute("DELETE FROM serving.region_summary WHERE gold_version != %s", (int(gold_version),))
            conn.commit()

        now_ts = time.time()
        manifest = {
            "gold_version": int(gold_version),
            "published_at": datetime.fromtimestamp(now_ts, tz=timezone.utc).isoformat(),
            "cdc_delay_seconds": round(cdc_delay, 3),
            "account_rows": len(fact_params),
            "region_rows": len(region_params),
        }
        _put_json("manifests/latest.json", manifest)

        PIPELINE_GOLD_VERSION.set(int(gold_version))
        PIPELINE_PUBLISHED_SECONDS.set(now_ts)
        PIPELINE_CDC_DELAY_SECONDS.set(cdc_delay)
        st["row_count"] = len(fact_params)
        return {"step": "publish", "changed": True, **manifest}


# ---------------------------------------------------------------------------
# Documents Pipeline Steps
# ---------------------------------------------------------------------------
def _qdrant_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if QDRANT_API_KEY:
        headers["api-key"] = QDRANT_API_KEY
    return headers


@app.post("/steps/docs_bronze", dependencies=[Depends(verify_token)])
def step_docs_bronze(req: StepRequest | None = None) -> dict[str, Any]:
    with _step_lifecycle("docs_bronze", req, ["seed/documents.json"], ["bronze/documents"]) as st:
        docs_path = SEED_DIR / "documents.json"
        if not docs_path.is_file():
            raise HTTPException(status_code=404, detail=f"Missing {docs_path}")
        raw_bytes = docs_path.read_bytes()
        sha = hashlib.sha256(raw_bytes).hexdigest()
        prev_state = _get_json("manifests/docs_state.json") or {}
        existing_silver, _ = _read_delta_df("silver/documents")

        qdrant_ready = False
        try:
            with httpx.Client(timeout=5.0) as client:
                r = client.get(f"{QDRANT_URL}/collections/{QDRANT_COLLECTION}", headers=_qdrant_headers())
                if r.status_code == 200:
                    pts = (r.json().get("result") or {}).get("points_count") or 0
                    qdrant_ready = int(pts) > 0
        except Exception:
            qdrant_ready = False

        if prev_state.get("sha256") == sha and existing_silver is not None and qdrant_ready:
            st["row_count"] = 0
            return {"step": "docs_bronze", "changed": False, "rows_ingested": 0}

        docs = json.loads(raw_bytes.decode("utf-8"))
        pa_tbl = pa.Table.from_pylist(docs, schema=SILVER_SCHEMAS["documents"])
        _write_delta("bronze/documents", pa_tbl, mode="overwrite")
        _put_json("manifests/docs_state.json", {"sha256": sha, "count": len(docs)})
        st["row_count"] = len(docs)
        return {"step": "docs_bronze", "changed": True, "rows_ingested": len(docs)}


@app.post("/steps/docs_silver", dependencies=[Depends(verify_token)])
def step_docs_silver(req: StepRequest | None = None) -> dict[str, Any]:
    with _step_lifecycle("docs_silver", req, ["bronze/documents"], ["silver/documents"]) as st:
        df, _ = _read_delta_df("bronze/documents")
        if df is None:
            raise HTTPException(status_code=400, detail="bronze/documents missing")
        deduped = df.drop_duplicates(subset=["id"], keep="last").to_dict(orient="records")
        pa_tbl = pa.Table.from_pylist(deduped, schema=SILVER_SCHEMAS["documents"])
        _write_delta("silver/documents", pa_tbl, mode="overwrite")
        st["row_count"] = len(deduped)
        return {"step": "docs_silver", "changed": True, "rows": len(deduped)}


@app.post("/steps/docs_contract", dependencies=[Depends(verify_token)])
def step_docs_contract(req: StepRequest | None = None) -> dict[str, Any]:
    with _step_lifecycle("docs_contract", req, ["silver/documents"], ["contracts/docs"]) as st:
        results = _run_contracts({"documents"}, "docs")
        st["row_count"] = len(results)
        return {"step": "docs_contract", "changed": True, "checks_passed": len(results)}


@app.post("/steps/docs_embed", dependencies=[Depends(verify_token)])
def step_docs_embed(req: StepRequest | None = None) -> dict[str, Any]:
    with _step_lifecycle("docs_embed", req, ["silver/documents"], [f"qdrant/{QDRANT_COLLECTION}"]) as st:
        df, _ = _read_delta_df("silver/documents")
        if df is None or df.empty:
            raise HTTPException(status_code=400, detail="silver/documents missing or empty")
        docs = df.to_dict(orient="records")

        api_key = _litellm_api_key()
        vectors: list[list[float]] = []
        with httpx.Client(timeout=60.0) as client:
            for i in range(0, len(docs), 16):
                batch = docs[i : i + 16]
                texts = [f"{d['title']}\n\n{d['content']}" for d in batch]
                resp = client.post(
                    f"{LITELLM_URL}/v1/embeddings",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={"model": "embed", "input": texts},
                )
                resp.raise_for_status()
                items = sorted(resp.json()["data"], key=lambda x: x["index"])
                for item in items:
                    vec = item["embedding"]
                    if len(vec) != 384:
                        raise RuntimeError(f"Expected 384-dim embedding, got {len(vec)}")
                    vectors.append(vec)

        headers = _qdrant_headers()
        with httpx.Client(timeout=30.0) as client:
            col_url = f"{QDRANT_URL}/collections/{QDRANT_COLLECTION}"
            chk = client.get(col_url, headers=headers)
            if chk.status_code == 404:
                cr = client.put(
                    col_url,
                    headers=headers,
                    json={"vectors": {"size": 384, "distance": "Cosine"}},
                )
                cr.raise_for_status()
            else:
                chk.raise_for_status()

            for field in ("id", "doc_id", "category", "min_role"):
                idx_r = client.put(
                    f"{col_url}/index",
                    headers=headers,
                    json={"field_name": field, "field_schema": "keyword"},
                )
                idx_r.raise_for_status()

            points = []
            current_ids: set[str] = set()
            for doc, vec in zip(docs, vectors):
                pid = str(uuid.uuid5(uuid.NAMESPACE_URL, str(doc["id"])))
                current_ids.add(pid)
                points.append({
                    "id": pid,
                    "vector": vec,
                    "payload": {
                        "id": str(doc["id"]),
                        "doc_id": str(doc["id"]),
                        "title": str(doc["title"]),
                        "category": str(doc["category"]),
                        "min_role": str(doc["min_role"]),
                        "content": str(doc["content"]),
                    },
                })

            up_r = client.put(
                f"{col_url}/points?wait=true",
                headers=headers,
                json={"points": points},
            )
            up_r.raise_for_status()

            # Delete stale points not present in silver/documents
            existing_ids: set[str] = set()
            next_offset = None
            while True:
                scroll_body: dict[str, Any] = {"limit": 200, "with_payload": False, "with_vector": False}
                if next_offset is not None:
                    scroll_body["offset"] = next_offset
                sr = client.post(f"{col_url}/points/scroll", headers=headers, json=scroll_body)
                sr.raise_for_status()
                res = sr.json().get("result") or {}
                for pt in res.get("points") or []:
                    existing_ids.add(str(pt["id"]))
                next_offset = res.get("next_page_offset")
                if not next_offset:
                    break

            stale_ids = sorted(existing_ids - current_ids)
            if stale_ids:
                dr = client.post(
                    f"{col_url}/points/delete?wait=true",
                    headers=headers,
                    json={"points": stale_ids},
                )
                dr.raise_for_status()

        st["row_count"] = len(points)
        return {"step": "docs_embed", "changed": True, "upserted": len(points)}


# ---------------------------------------------------------------------------
# Mandatory Read Endpoints (API-SPEC.md)
# ---------------------------------------------------------------------------
@app.get("/publication", dependencies=[Depends(verify_token)])
def get_publication() -> dict[str, Any]:
    manifest = _get_json("manifests/latest.json")
    if not manifest:
        return {"gold_version": None, "published_at": None}
    return manifest


@app.get("/facts/{account_id}", dependencies=[Depends(verify_token)])
def get_account_facts(account_id: str) -> dict[str, Any]:
    with psycopg.connect(POSTGRES_DSN) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    account_id, display_name, region, segment, status,
                    credit_vnd, confirmed_orders_count, confirmed_total_vnd,
                    open_credit_requests_count, gold_version, updated_at
                FROM serving.account_features
                WHERE account_id = %s
                """,
                (account_id,),
            )
            row = cur.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Account {account_id} not found in Gold serving")
    return {
        "account_id": row[0],
        "display_name": row[1],
        "region": row[2],
        "segment": row[3],
        "status": row[4],
        "credit_vnd": int(row[5]),
        "confirmed_orders_count": int(row[6]),
        "confirmed_total_vnd": int(row[7]),
        "open_credit_requests_count": int(row[8]),
        "gold_version": int(row[9]),
        "updated_at": row[10].isoformat() if row[10] else None,
    }


@app.get("/gold/region_summary", dependencies=[Depends(verify_token)])
def get_region_summary() -> dict[str, Any]:
    with psycopg.connect(POSTGRES_DSN) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    region, accounts_count, confirmed_orders_count,
                    confirmed_total_vnd, gold_version
                FROM serving.region_summary
                ORDER BY region
                """
            )
            rows = cur.fetchall()
    gold_version = int(rows[0][4]) if rows else None
    return {
        "gold_version": gold_version,
        "rows": [
            {
                "region": r[0],
                "accounts_count": int(r[1]),
                "confirmed_orders_count": int(r[2]),
                "confirmed_total_vnd": int(r[3]),
                "gold_version": int(r[4]),
            }
            for r in rows
        ],
    }


@app.get("/tables", dependencies=[Depends(verify_token)])
def get_tables() -> dict[str, Any]:
    tables: dict[str, Any] = {}
    for rel in (
        "bronze/cdc",
        "silver/accounts",
        "silver/orders",
        "silver/credit_requests",
        "silver/documents",
        "gold/account_facts",
        "gold/region_summary",
    ):
        df, ver = _read_delta_df(rel)
        tables[rel] = {
            "exists": df is not None,
            "version": int(ver) if ver is not None else None,
            "rows": int(len(df)) if df is not None else 0,
        }
    return {"tables": tables}


@app.get("/lineage/events", dependencies=[Depends(verify_token)])
def get_lineage_events(limit: int = Query(default=20, ge=1, le=200)) -> dict[str, Any]:
    client = _minio_client()
    if not client.bucket_exists(LAKE_BUCKET):
        return {"events": []}
    objs = list(client.list_objects(LAKE_BUCKET, prefix="lineage/", recursive=True))
    objs.sort(key=lambda o: o.object_name, reverse=True)
    events = []
    for obj in objs[:limit]:
        data = _get_json(obj.object_name)
        if data is not None:
            events.append(data)
    return {"events": events}
