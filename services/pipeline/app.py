"""Lakehouse Pipeline Service: CDC Bronze -> Silver -> ODCS Contract -> Gold -> Publish & Qdrant."""
import io
import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import duckdb
import httpx
import pandas as pd
import psycopg
import yaml
from confluent_kafka import Consumer, TopicPartition
from deltalake import DeltaTable, write_deltalake
from fastapi import Depends, FastAPI, Header, HTTPException, Response
from minio import Minio
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, generate_latest

app = FastAPI(title="Day 28 Lakehouse Pipeline", version="1.0.0")

PIPELINE_TOKEN = os.getenv("PIPELINE_TOKEN", "dev_pipeline_token")
POSTGRES_DSN = os.getenv("POSTGRES_DSN", "postgresql://ingest:dev_ingest_pw@postgres:5432/capstone")
KAFKA_BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP", "kafka:9092")
MINIO_ENDPOINT = os.getenv("MINIO_ENDPOINT", "http://minio:9000")
MINIO_ACCESS_KEY = os.getenv("MINIO_ACCESS_KEY", "minioadmin")
MINIO_SECRET_KEY = os.getenv("MINIO_SECRET_KEY", "dev_minio_password_change_me")
QDRANT_URL = os.getenv("QDRANT_URL", "http://qdrant:6333")
QDRANT_API_KEY = os.getenv("QDRANT_API_KEY", "dev_qdrant_api_key_change_me")
LITELLM_URL = os.getenv("LITELLM_URL", "http://litellm:4000")
LITELLM_API_KEY = os.getenv("LITELLM_API_KEY", "dev_litellm_master_key")
CONTRACTS_DIR = Path(os.getenv("CONTRACTS_DIR", "/app/contracts"))
SEED_DIR = Path(os.getenv("SEED_DIR", "/app/seed"))
BUCKET = "lake"

TOPICS = ["day28.crm.accounts", "day28.erp.orders", "day28.erp.credit_requests"]

# Prometheus metrics
RUNS_TOTAL = Counter("pipeline_runs_total", "Total pipeline job runs", ["job", "status"])
CONTRACT_VIOLATIONS = Counter("pipeline_contract_violations_total", "Total ODCS contract violations")
GOLD_VERSION = Gauge("pipeline_gold_version", "Latest published Gold Delta version")
CDC_LAG_SECONDS = Gauge("pipeline_cdc_lag_seconds", "Estimated CDC lag in seconds")
LAST_SUCCESS_TS = Gauge("pipeline_last_success_timestamp", "Unix timestamp of last successful publish")


def verify_token(authorization: str = Header(default="")) -> None:
    if not authorization.startswith("Bearer ") or authorization[7:] != PIPELINE_TOKEN:
        raise HTTPException(status_code=401, detail="Invalid pipeline token")


def _minio_client() -> Minio:
    endpoint = MINIO_ENDPOINT.replace("http://", "").replace("https://", "")
    secure = MINIO_ENDPOINT.startswith("https://")
    client = Minio(endpoint, access_key=MINIO_ACCESS_KEY, secret_key=MINIO_SECRET_KEY, secure=secure)
    if not client.bucket_exists(BUCKET):
        client.make_bucket(BUCKET)
    return client


def _storage_options() -> dict[str, str]:
    return {
        "AWS_ENDPOINT_URL": MINIO_ENDPOINT,
        "AWS_ACCESS_KEY_ID": MINIO_ACCESS_KEY,
        "AWS_SECRET_ACCESS_KEY": MINIO_SECRET_KEY,
        "AWS_REGION": "us-east-1",
        "AWS_ALLOW_HTTP": "true",
        "AWS_S3_ALLOW_UNSAFE_RENAME": "true",
    }


def _put_json(key: str, payload: Any) -> None:
    client = _minio_client()
    raw = json.dumps(payload, ensure_ascii=False, indent=2, default=str).encode("utf-8")
    client.put_object(BUCKET, key, io.BytesIO(raw), length=len(raw), content_type="application/json")


def _emit_lineage(job_name: str, run_id: str, event_type: str, row_count: int = 0, error: str = "") -> None:
    now = datetime.now(timezone.utc)
    event = {
        "eventType": event_type,
        "eventTime": now.isoformat(),
        "run": {"runId": run_id},
        "job": {"namespace": "day28.lakehouse", "name": job_name},
        "outputs": [{"namespace": "s3://lake", "name": job_name, "facets": {"outputStatistics": {"rowCount": row_count}}}],
    }
    if error:
        event["run"]["facets"] = {"errorMessage": {"message": error, "programmingLanguage": "python"}}
    key = f"lineage/{now.strftime('%Y%m%d')}/{job_name}_{run_id}_{event_type.lower()}.json"
    _put_json(key, event)


def _read_delta_df(table_path: str) -> pd.DataFrame:
    uri = f"s3://{BUCKET}/{table_path}"
    dt = DeltaTable(uri, storage_options=_storage_options())
    return dt.to_pandas()


def _write_delta_df(table_path: str, df: pd.DataFrame, mode: str = "overwrite") -> int:
    uri = f"s3://{BUCKET}/{table_path}"
    write_deltalake(uri, df, mode=mode, storage_options=_storage_options())
    dt = DeltaTable(uri, storage_options=_storage_options())
    return dt.version()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/metrics")
def metrics() -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/jobs/seed", dependencies=[Depends(verify_token)])
def job_seed() -> dict[str, Any]:
    accounts = json.loads((SEED_DIR / "accounts.json").read_text(encoding="utf-8"))
    orders = json.loads((SEED_DIR / "orders.json").read_text(encoding="utf-8"))
    reqs = json.loads((SEED_DIR / "credit_requests.json").read_text(encoding="utf-8"))

    with psycopg.connect(POSTGRES_DSN) as conn:
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO crm.accounts (id, display_name, region, segment, status, credit_vnd, updated_at)
                VALUES (%(id)s, %(display_name)s, %(region)s, %(segment)s, %(status)s, %(credit_vnd)s, %(updated_at)s)
                ON CONFLICT (id) DO NOTHING
                """,
                accounts,
            )
            cur.executemany(
                """
                INSERT INTO erp.orders (id, account_id, amount_vnd, status, updated_at)
                VALUES (%(id)s, %(account_id)s, %(amount_vnd)s, %(status)s, %(updated_at)s)
                ON CONFLICT (id) DO NOTHING
                """,
                orders,
            )
            cur.executemany(
                """
                INSERT INTO erp.credit_requests (id, account_id, requested_vnd, reason, status, idempotency_key, updated_at)
                VALUES (%(id)s, %(account_id)s, %(requested_vnd)s, %(reason)s, %(status)s, %(idempotency_key)s, %(updated_at)s)
                ON CONFLICT (id) DO NOTHING
                """,
                reqs,
            )
        conn.commit()
    RUNS_TOTAL.labels(job="seed", status="success").inc()
    return {"seeded": {"accounts": len(accounts), "orders": len(orders), "credit_requests": len(reqs)}}


@app.post("/jobs/bronze", dependencies=[Depends(verify_token)])
def job_bronze() -> dict[str, Any]:
    run_id = str(uuid.uuid4())
    _emit_lineage("bronze_ingest", run_id, "START")
    try:
        existing_keys: set[tuple[str, int]] = set()
        try:
            existing_df = _read_delta_df("bronze/cdc")
            existing_keys = set(zip(existing_df["topic"], existing_df["offset_id"]))
        except Exception:
            pass

        consumer = Consumer(
            {
                "bootstrap.servers": KAFKA_BOOTSTRAP,
                "group.id": "day28-bronze-reader",
                "auto.offset.reset": "earliest",
                "enable.auto.commit": False,
            }
        )
        partitions = [TopicPartition(t, 0, 0) for t in TOPICS]
        consumer.assign(partitions)

        rows = []
        empty_polls = 0
        while empty_polls < 3:
            msg = consumer.poll(1.0)
            if msg is None:
                empty_polls += 1
                continue
            empty_polls = 0
            if msg.error():
                continue
            topic = msg.topic()
            offset_id = msg.offset()
            if (topic, offset_id) in existing_keys:
                continue
            raw_val = msg.value()
            if raw_val is None:
                # Tombstone
                rows.append(
                    {
                        "topic": topic,
                        "offset_id": offset_id,
                        "key_id": (msg.key() or b"").decode("utf-8", errors="ignore"),
                        "op": "tombstone",
                        "after_json": None,
                        "source_ms": int(time.time() * 1000),
                    }
                )
                continue
            payload = json.loads(raw_val.decode("utf-8"))
            op = payload.get("op", "r")
            after = payload.get("after") if op != "d" else payload.get("before")
            key_id = str((after or {}).get("id", ""))
            source_ms = int((payload.get("source") or {}).get("ts_ms", time.time() * 1000))
            rows.append(
                {
                    "topic": topic,
                    "offset_id": offset_id,
                    "key_id": key_id,
                    "op": op,
                    "after_json": json.dumps(after, ensure_ascii=False) if after is not None else None,
                    "source_ms": source_ms,
                }
            )
        consumer.close()

        if rows:
            df = pd.DataFrame(rows)
            _write_delta_df("bronze/cdc", df, mode="append")
            max_ms = max(r["source_ms"] for r in rows)
            CDC_LAG_SECONDS.set(max(0.0, time.time() - max_ms / 1000.0))

        _emit_lineage("bronze_ingest", run_id, "COMPLETE", row_count=len(rows))
        RUNS_TOTAL.labels(job="bronze", status="success").inc()
        return {"ingested": len(rows)}
    except Exception as exc:
        _emit_lineage("bronze_ingest", run_id, "FAIL", error=str(exc))
        RUNS_TOTAL.labels(job="bronze", status="fail").inc()
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/jobs/silver", dependencies=[Depends(verify_token)])
def job_silver() -> dict[str, Any]:
    run_id = str(uuid.uuid4())
    _emit_lineage("silver_transform", run_id, "START")
    try:
        bronze_df = _read_delta_df("bronze/cdc")
        topic_map = {
            "day28.crm.accounts": "accounts",
            "day28.erp.orders": "orders",
            "day28.erp.credit_requests": "credit_requests",
        }
        counts = {}
        for topic, table_name in topic_map.items():
            sub = bronze_df[(bronze_df["topic"] == topic) & (bronze_df["op"] != "tombstone")].sort_values("offset_id")
            latest: dict[str, dict] = {}
            for _, row in sub.iterrows():
                if row["after_json"] is None:
                    continue
                rec = json.loads(row["after_json"])
                rec_id = rec.get("id") or row["key_id"]
                if row["op"] == "d":
                    latest.pop(rec_id, None)
                else:
                    latest[rec_id] = rec
            df = pd.DataFrame(list(latest.values()))
            if not df.empty:
                _write_delta_df(f"silver/{table_name}", df, mode="overwrite")
            counts[table_name] = len(df)

        # Documents from seed/docs_*
        docs_path = SEED_DIR / "documents.json"
        docs = json.loads(docs_path.read_text(encoding="utf-8")) if docs_path.exists() else []
        docs_df = pd.DataFrame(docs)
        if not docs_df.empty:
            _write_delta_df("silver/documents", docs_df, mode="overwrite")
        counts["documents"] = len(docs_df)

        total = sum(counts.values())
        _emit_lineage("silver_transform", run_id, "COMPLETE", row_count=total)
        RUNS_TOTAL.labels(job="silver", status="success").inc()
        return {"silver_counts": counts}
    except Exception as exc:
        _emit_lineage("silver_transform", run_id, "FAIL", error=str(exc))
        RUNS_TOTAL.labels(job="silver", status="fail").inc()
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/jobs/contract", dependencies=[Depends(verify_token)])
def job_contract() -> dict[str, Any]:
    contract_file = CONTRACTS_DIR / "silver_contracts.yaml"
    spec = yaml.safe_load(contract_file.read_text(encoding="utf-8"))
    checks = spec.get("checks", [])

    con = duckdb.connect(database=":memory:")
    for tbl in ["accounts", "orders", "credit_requests", "documents"]:
        df = _read_delta_df(f"silver/{tbl}")
        con.register(tbl, df)

    results = []
    violations = 0
    for chk in checks:
        count = int(con.execute(chk["sql"]).fetchone()[0])
        results.append({"name": chk["name"], "table": chk["table"], "violations": count})
        if count > 0:
            violations += count
    con.close()

    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    report = {"timestamp": ts, "total_checks": len(checks), "total_violations": violations, "results": results}
    _put_json(f"contracts/report_{ts}.json", report)

    if violations > 0:
        CONTRACT_VIOLATIONS.inc(violations)
        _put_json(f"quarantine/violation_{ts}.json", report)
        RUNS_TOTAL.labels(job="contract", status="fail").inc()
        raise HTTPException(status_code=422, detail=report)

    RUNS_TOTAL.labels(job="contract", status="success").inc()
    return report


@app.post("/jobs/gold", dependencies=[Depends(verify_token)])
def job_gold() -> dict[str, Any]:
    run_id = str(uuid.uuid4())
    _emit_lineage("silver_to_gold", run_id, "START")
    try:
        con = duckdb.connect(database=":memory:")
        con.register("accounts", _read_delta_df("silver/accounts"))
        con.register("orders", _read_delta_df("silver/orders"))
        con.register("credit_requests", _read_delta_df("silver/credit_requests"))

        account_facts = con.execute(
            """
            SELECT
                a.id AS account_id,
                a.display_name,
                a.region,
                a.segment,
                a.status,
                CAST(a.credit_vnd AS BIGINT) AS credit_vnd,
                COALESCE(o.confirmed_orders_count, 0) AS confirmed_orders_count,
                COALESCE(o.confirmed_total_vnd, 0) AS confirmed_total_vnd,
                COALESCE(r.open_credit_requests_count, 0) AS open_credit_requests_count
            FROM accounts a
            LEFT JOIN (
                SELECT
                    account_id,
                    COUNT(*) AS confirmed_orders_count,
                    COALESCE(SUM(CAST(amount_vnd AS BIGINT)), 0) AS confirmed_total_vnd
                FROM orders
                WHERE status IN ('confirmed', 'paid')
                GROUP BY account_id
            ) o ON a.id = o.account_id
            LEFT JOIN (
                SELECT
                    account_id,
                    COUNT(*) AS open_credit_requests_count
                FROM credit_requests
                WHERE status = 'submitted'
                GROUP BY account_id
            ) r ON a.id = r.account_id
            """
        ).df()

        region_summary = con.execute(
            """
            SELECT
                region,
                COUNT(*) AS accounts_count,
                COALESCE(SUM(confirmed_orders_count), 0) AS confirmed_orders_count,
                COALESCE(SUM(confirmed_total_vnd), 0) AS confirmed_total_vnd
            FROM account_facts
            GROUP BY region
            """
        ).df()
        con.close()

        ver = _write_delta_df("gold/account_facts", account_facts, mode="overwrite")
        _write_delta_df("gold/region_summary", region_summary, mode="overwrite")

        _emit_lineage("silver_to_gold", run_id, "COMPLETE", row_count=len(account_facts))
        RUNS_TOTAL.labels(job="gold", status="success").inc()
        return {"gold_version": ver, "account_facts_rows": len(account_facts), "region_summary_rows": len(region_summary)}
    except Exception as exc:
        _emit_lineage("silver_to_gold", run_id, "FAIL", error=str(exc))
        RUNS_TOTAL.labels(job="gold", status="fail").inc()
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/jobs/publish", dependencies=[Depends(verify_token)])
def job_publish() -> dict[str, Any]:
    dt_facts = DeltaTable(f"s3://{BUCKET}/gold/account_facts", storage_options=_storage_options())
    gold_ver = dt_facts.version()
    facts_df = dt_facts.to_pandas()
    region_df = _read_delta_df("gold/region_summary")

    with psycopg.connect(POSTGRES_DSN) as conn:
        with conn.cursor() as cur:
            for row in facts_df.to_dict(orient="records"):
                row["gold_version"] = gold_ver
                cur.execute(
                    """
                    INSERT INTO serving.account_features (
                        account_id, display_name, region, segment, status, credit_vnd,
                        confirmed_orders_count, confirmed_total_vnd, open_credit_requests_count, gold_version, updated_at
                    ) VALUES (
                        %(account_id)s, %(display_name)s, %(region)s, %(segment)s, %(status)s, %(credit_vnd)s,
                        %(confirmed_orders_count)s, %(confirmed_total_vnd)s, %(open_credit_requests_count)s, %(gold_version)s, NOW()
                    )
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
                    row,
                )
            for row in region_df.to_dict(orient="records"):
                row["gold_version"] = gold_ver
                cur.execute(
                    """
                    INSERT INTO serving.region_summary (
                        region, accounts_count, confirmed_orders_count, confirmed_total_vnd, gold_version, updated_at
                    ) VALUES (
                        %(region)s, %(accounts_count)s, %(confirmed_orders_count)s, %(confirmed_total_vnd)s, %(gold_version)s, NOW()
                    )
                    ON CONFLICT (region) DO UPDATE SET
                        accounts_count = EXCLUDED.accounts_count,
                        confirmed_orders_count = EXCLUDED.confirmed_orders_count,
                        confirmed_total_vnd = EXCLUDED.confirmed_total_vnd,
                        gold_version = EXCLUDED.gold_version,
                        updated_at = NOW()
                    """,
                    row,
                )
        conn.commit()

    manifest = {
        "gold_version": gold_ver,
        "published_at": datetime.now(timezone.utc).isoformat(),
        "account_facts_rows": len(facts_df),
    }
    _put_json("manifests/latest.json", manifest)
    GOLD_VERSION.set(gold_ver)
    LAST_SUCCESS_TS.set(time.time())
    RUNS_TOTAL.labels(job="publish", status="success").inc()
    return manifest


@app.post("/jobs/qdrant", dependencies=[Depends(verify_token)])
def job_qdrant() -> dict[str, Any]:
    docs_df = _read_delta_df("silver/documents")
    docs = docs_df.to_dict(orient="records")
    if not docs:
        return {"indexed": 0}

    texts = [f"{d['title']}\n{d['content']}" for d in docs]
    with httpx.Client(timeout=60.0) as client:
        emb_resp = client.post(
            f"{LITELLM_URL}/embeddings",
            headers={"Authorization": f"Bearer {LITELLM_API_KEY}"},
            json={"model": "embed", "input": texts},
        )
        emb_resp.raise_for_status()
        vectors = [item["embedding"] for item in emb_resp.json()["data"]]

        q_headers = {"api-key": QDRANT_API_KEY}
        client.put(
            f"{QDRANT_URL}/collections/policy_docs",
            headers=q_headers,
            json={"vectors": {"size": len(vectors[0]), "distance": "Cosine"}},
        )
        points = [
            {
                "id": idx + 1,
                "vector": vectors[idx],
                "payload": {
                    "doc_id": docs[idx]["id"],
                    "title": docs[idx]["title"],
                    "category": docs[idx]["category"],
                    "min_role": docs[idx]["min_role"],
                    "content": docs[idx]["content"],
                },
            }
            for idx in range(len(docs))
        ]
        up_resp = client.put(
            f"{QDRANT_URL}/collections/policy_docs/points?wait=true",
            headers=q_headers,
            json={"points": points},
        )
        up_resp.raise_for_status()

    RUNS_TOTAL.labels(job="qdrant", status="success").inc()
    return {"indexed": len(points)}
