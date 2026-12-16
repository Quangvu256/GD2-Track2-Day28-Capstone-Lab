from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from airflow import DAG
from airflow.exceptions import AirflowFailException
from airflow.operators.python import PythonOperator, ShortCircuitOperator

PIPELINE_URL = os.getenv("PIPELINE_URL", "http://pipeline:8000").rstrip("/")
PIPELINE_TOKEN = os.getenv("PIPELINE_TOKEN", "dev_pipeline_token")


def _call_pipeline_step(step: str, **context) -> dict:
    run_id = str(context.get("run_id") or "")
    body = json.dumps({"airflow_run_id": run_id}).encode("utf-8")
    req = urllib.request.Request(
        f"{PIPELINE_URL}/steps/{step}",
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {PIPELINE_TOKEN}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        if exc.code == 422:
            raise AirflowFailException(
                f"Step {step} rejected by data contract (HTTP 422): {err_body}"
            ) from exc
        raise RuntimeError(f"Step {step} failed with HTTP {exc.code}: {err_body}") from exc


def _short_circuit_step(step: str, **context) -> bool:
    res = _call_pipeline_step(step, **context)
    return bool(res.get("changed", False))


default_args = {
    "owner": "day28-data",
    "depends_on_past": False,
    "retries": 2,
    "retry_delay": timedelta(seconds=20),
}

with DAG(
    dag_id="cdc_pipeline",
    default_args=default_args,
    description="CDC Bronze -> Silver -> Contract -> Gold -> Publish",
    schedule="* * * * *",
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    catchup=False,
    max_active_runs=1,
    tags=["day28", "cdc", "lakehouse"],
) as cdc_dag:
    t_bronze = ShortCircuitOperator(
        task_id="bronze",
        python_callable=_short_circuit_step,
        op_kwargs={"step": "bronze"},
    )
    t_silver = PythonOperator(
        task_id="silver",
        python_callable=_call_pipeline_step,
        op_kwargs={"step": "silver"},
    )
    t_contract = PythonOperator(
        task_id="contract",
        python_callable=_call_pipeline_step,
        op_kwargs={"step": "contract"},
    )
    t_gold = PythonOperator(
        task_id="gold",
        python_callable=_call_pipeline_step,
        op_kwargs={"step": "gold"},
    )
    t_publish = PythonOperator(
        task_id="publish",
        python_callable=_call_pipeline_step,
        op_kwargs={"step": "publish"},
    )

    t_bronze >> t_silver >> t_contract >> t_gold >> t_publish


with DAG(
    dag_id="docs_pipeline",
    default_args=default_args,
    description="Documents Bronze -> Silver -> Contract -> Embed (Qdrant)",
    schedule="*/10 * * * *",
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    catchup=False,
    max_active_runs=1,
    tags=["day28", "docs", "qdrant"],
) as docs_dag:
    d_bronze = ShortCircuitOperator(
        task_id="docs_bronze",
        python_callable=_short_circuit_step,
        op_kwargs={"step": "docs_bronze"},
    )
    d_silver = PythonOperator(
        task_id="docs_silver",
        python_callable=_call_pipeline_step,
        op_kwargs={"step": "docs_silver"},
    )
    d_contract = PythonOperator(
        task_id="docs_contract",
        python_callable=_call_pipeline_step,
        op_kwargs={"step": "docs_contract"},
    )
    d_embed = PythonOperator(
        task_id="docs_embed",
        python_callable=_call_pipeline_step,
        op_kwargs={"step": "docs_embed"},
    )

    d_bronze >> d_silver >> d_contract >> d_embed
