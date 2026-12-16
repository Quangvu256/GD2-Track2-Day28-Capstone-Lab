#!/usr/bin/env bash
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
  -- 7 least-privilege roles
  DO \$\$
  BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'litellm') THEN
      CREATE ROLE litellm LOGIN PASSWORD '${LITELLM_DB_PASSWORD:-dev_litellm_pw}';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'airflow') THEN
      CREATE ROLE airflow LOGIN PASSWORD '${AIRFLOW_DB_PASSWORD:-dev_airflow_pw}';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'agent_state') THEN
      CREATE ROLE agent_state LOGIN PASSWORD '${AGENT_DB_PASSWORD:-dev_agent_pw}';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'langfuse') THEN
      CREATE ROLE langfuse LOGIN PASSWORD '${LANGFUSE_DB_PASSWORD:-dev_langfuse_pw}';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'ingest') THEN
      CREATE ROLE ingest LOGIN PASSWORD '${INGEST_DB_PASSWORD:-dev_ingest_pw}';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'agent_app') THEN
      CREATE ROLE agent_app LOGIN PASSWORD '${APP_DB_PASSWORD:-dev_app_pw}';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'cdc') THEN
      CREATE ROLE cdc WITH REPLICATION LOGIN PASSWORD '${CDC_PASSWORD:-dev_cdc_pw}';
    END IF;
  END
  \$\$;

  -- 4 additional databases (capstone is created by POSTGRES_DB)
  SELECT 'CREATE DATABASE litellm OWNER litellm'
    WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'litellm')\gexec
  SELECT 'CREATE DATABASE airflow OWNER airflow'
    WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'airflow')\gexec
  SELECT 'CREATE DATABASE agent OWNER agent_state'
    WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'agent')\gexec
  SELECT 'CREATE DATABASE langfuse OWNER langfuse'
    WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'langfuse')\gexec
EOSQL

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "capstone" <<-EOSQL
  CREATE EXTENSION IF NOT EXISTS vector;

  CREATE SCHEMA IF NOT EXISTS crm;
  CREATE SCHEMA IF NOT EXISTS erp;
  CREATE SCHEMA IF NOT EXISTS serving;
  CREATE SCHEMA IF NOT EXISTS audit;

  CREATE TABLE IF NOT EXISTS crm.accounts (
    id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    region TEXT NOT NULL,
    segment TEXT NOT NULL CHECK (segment IN ('sme', 'mid', 'enterprise')),
    status TEXT NOT NULL CHECK (status IN ('active', 'paused', 'pending')),
    credit_vnd BIGINT NOT NULL CHECK (credit_vnd >= 0),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
  );

  CREATE TABLE IF NOT EXISTS erp.orders (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES crm.accounts(id) ON DELETE CASCADE,
    amount_vnd BIGINT NOT NULL CHECK (amount_vnd >= 0),
    status TEXT NOT NULL CHECK (status IN ('draft', 'confirmed', 'paid')),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
  );

  CREATE TABLE IF NOT EXISTS erp.credit_requests (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES crm.accounts(id) ON DELETE CASCADE,
    requested_vnd BIGINT NOT NULL CHECK (requested_vnd > 0),
    reason TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('submitted', 'approved', 'rejected')),
    idempotency_key TEXT UNIQUE NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
  );

  CREATE TABLE IF NOT EXISTS serving.account_features (
    account_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    region TEXT NOT NULL,
    segment TEXT NOT NULL,
    status TEXT NOT NULL,
    credit_vnd BIGINT NOT NULL,
    confirmed_orders_count BIGINT NOT NULL DEFAULT 0,
    confirmed_total_vnd BIGINT NOT NULL DEFAULT 0,
    open_credit_requests_count BIGINT NOT NULL DEFAULT 0,
    gold_version BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
  );

  CREATE TABLE IF NOT EXISTS serving.region_summary (
    region TEXT PRIMARY KEY,
    accounts_count BIGINT NOT NULL DEFAULT 0,
    confirmed_orders_count BIGINT NOT NULL DEFAULT 0,
    confirmed_total_vnd BIGINT NOT NULL DEFAULT 0,
    gold_version BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
  );

  CREATE TABLE IF NOT EXISTS audit.events (
    id BIGSERIAL PRIMARY KEY,
    actor TEXT NOT NULL,
    role TEXT NOT NULL,
    action TEXT NOT NULL,
    target_id TEXT,
    detail JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
  );

  -- Publication for Debezium CDC
  DO \$\$
  BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_publication WHERE pubname = 'day28_publication') THEN
      CREATE PUBLICATION day28_publication FOR TABLE crm.accounts, erp.orders, erp.credit_requests;
    END IF;
  END
  \$\$;

  -- Least-privilege grants
  GRANT USAGE ON SCHEMA crm, erp, serving, audit TO ingest, agent_app;
  GRANT USAGE ON SCHEMA crm, erp TO cdc;

  -- cdc: REPLICATION + SELECT only on source tables
  GRANT SELECT ON crm.accounts, erp.orders, erp.credit_requests TO cdc;

  -- ingest: SELECT source, read/write serving & audit
  GRANT SELECT ON ALL TABLES IN SCHEMA crm, erp TO ingest;
  GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA serving, audit TO ingest;
  GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA audit TO ingest;

  -- agent_app: read CRM/ERP/serving, INSERT-only on erp.credit_requests & audit.events
  GRANT SELECT ON ALL TABLES IN SCHEMA crm, erp, serving TO agent_app;
  GRANT INSERT ON erp.credit_requests TO agent_app;
  GRANT INSERT ON audit.events TO agent_app;
  GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA audit TO agent_app;
EOSQL

# Deterministic idempotent seeding on clean volume init
if [[ -f /seed/accounts.json && -f /seed/orders.json && -f /seed/credit_requests.json ]]; then
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "capstone" <<-EOSQL
    INSERT INTO crm.accounts (id, display_name, region, segment, status, credit_vnd, updated_at)
    SELECT id, display_name, region, segment, status, credit_vnd, updated_at
    FROM jsonb_to_recordset(pg_read_file('/seed/accounts.json')::jsonb) AS x(
      id TEXT,
      display_name TEXT,
      region TEXT,
      segment TEXT,
      status TEXT,
      credit_vnd BIGINT,
      updated_at TIMESTAMPTZ
    )
    ON CONFLICT (id) DO NOTHING;

    INSERT INTO erp.orders (id, account_id, amount_vnd, status, updated_at)
    SELECT id, account_id, amount_vnd, status, updated_at
    FROM jsonb_to_recordset(pg_read_file('/seed/orders.json')::jsonb) AS x(
      id TEXT,
      account_id TEXT,
      amount_vnd BIGINT,
      status TEXT,
      updated_at TIMESTAMPTZ
    )
    ON CONFLICT (id) DO NOTHING;

    INSERT INTO erp.credit_requests (id, account_id, requested_vnd, reason, status, idempotency_key, updated_at)
    SELECT id, account_id, requested_vnd, reason, status, idempotency_key, updated_at
    FROM jsonb_to_recordset(pg_read_file('/seed/credit_requests.json')::jsonb) AS x(
      id TEXT,
      account_id TEXT,
      requested_vnd BIGINT,
      reason TEXT,
      status TEXT,
      idempotency_key TEXT,
      updated_at TIMESTAMPTZ
    )
    ON CONFLICT (id) DO NOTHING;
EOSQL
fi
