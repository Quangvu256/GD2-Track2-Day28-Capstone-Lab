"""Airflow DAG orchestrating Bronze -> Silver -> Contract -> Gold -> Publish -> Qdrant."""
import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timedelta

from airflow import DAG
from airflow.operators.python import PythonOperator

PIPELINE_URL = os.getenv("PIPELINE_URL", "http://pipeline:8000")
PIPELINE_TOKEN = os.getenv("PIPELINE_TOKEN", "dev_pipeline_token")


def _call_pipeline(endpoint: str) -> dict:
    req = urllib.request.Request(
        f"{PIPELINE_URL}{endpoint}",
        data=b"{}",
        method="POST",
        headers={
            "Authorization": f"Bearer {PIPELINE_TOKEN}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Pipeline {endpoint} failed with HTTP {exc.code}: {body}") from exc


with DAG(
    dag_id="day28_lakehouse_pipeline",
    default_args={
        "owner": "data-team",
        "depends_on_past": False,
        "retries": 1,
        "retry_delay": timedelta(seconds=15),
    },
    description="CDC Bronze -> Silver -> ODCS Contract -> Gold -> Publish & Qdrant",
    schedule="*/5 * * * *",
    start_date=datetime(2026, 1, 1),
    catchup=False,
    max_active_runs=1,
    tags=["day28", "lakehouse"],
) as dag:
    bronze = PythonOperator(
        task_id="bronze_ingest",
        python_callable=_call_pipeline,
        op_args=["/jobs/bronze"],
    )

    silver = PythonOperator(
        task_id="silver_transform",
        python_callable=_call_pipeline,
        op_args=["/jobs/silver"],
    )

    contract = PythonOperator(
        task_id="contract_check",
        python_callable=_call_pipeline,
        op_args=["/jobs/contract"],
        retries=0,  # Fail immediately on HTTP 422 without retry
    )

    gold = PythonOperator(
        task_id="silver_to_gold",
        python_callable=_call_pipeline,
        op_args=["/jobs/gold"],
    )

    publish = PythonOperator(
        task_id="publish_gold",
        python_callable=_call_pipeline,
        op_args=["/jobs/publish"],
    )

    qdrant = PythonOperator(
        task_id="index_qdrant",
        python_callable=_call_pipeline,
        op_args=["/jobs/qdrant"],
    )

    bronze >> silver >> contract >> gold >> publish >> qdrant
