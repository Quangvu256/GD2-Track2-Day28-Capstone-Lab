#!/usr/bin/env bash
set -euo pipefail

CONNECT_URL="${DEBEZIUM_CONNECT_URL:-http://connect:8083}"
CDC_PW="${CDC_PASSWORD:-dev_cdc_pw}"
CONNECTOR_NAME="day28-postgres-cdc"

echo "Waiting for Debezium Connect at ${CONNECT_URL}..."
ready=0
for i in $(seq 1 30); do
  if curl -sf "${CONNECT_URL}/connectors" >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 2
done
if [[ "$ready" -ne 1 ]]; then
  echo "ERROR: Debezium Connect not ready at ${CONNECT_URL}" >&2
  exit 1
fi

cat <<EOF > /tmp/connector-config.json
{
  "connector.class": "io.debezium.connector.postgresql.PostgresConnector",
  "tasks.max": "1",
  "database.hostname": "postgres",
  "database.port": "5432",
  "database.user": "cdc",
  "database.password": "${CDC_PW}",
  "database.dbname": "capstone",
  "topic.prefix": "vin",
  "schema.include.list": "crm,erp",
  "table.include.list": "crm.accounts,erp.orders,erp.credit_requests",
  "plugin.name": "pgoutput",
  "publication.name": "day28_publication",
  "publication.autocreate.mode": "disabled",
  "slot.name": "day28_slot",
  "snapshot.mode": "initial",
  "tombstones.on.delete": "true",
  "decimal.handling.mode": "string",
  "time.precision.mode": "connect",
  "key.converter": "org.apache.kafka.connect.json.JsonConverter",
  "key.converter.schemas.enable": "false",
  "value.converter": "org.apache.kafka.connect.json.JsonConverter",
  "value.converter.schemas.enable": "false"
}
EOF

echo "Registering Debezium connector ${CONNECTOR_NAME}..."
curl -sf -X PUT \
  -H "Content-Type: application/json" \
  --data @/tmp/connector-config.json \
  "${CONNECT_URL}/connectors/${CONNECTOR_NAME}/config"

echo ""
echo "Polling ${CONNECTOR_NAME} status for RUNNING..."
for i in $(seq 1 30); do
  status_json="$(curl -sf "${CONNECT_URL}/connectors/${CONNECTOR_NAME}/status" || true)"
  if [[ -n "$status_json" ]]; then
    if echo "$status_json" | grep -q '"state":"FAILED"'; then
      echo "ERROR: Connector or task FAILED: $status_json" >&2
      exit 1
    fi
    if echo "$status_json" | grep -q '"connector":{"state":"RUNNING"' && echo "$status_json" | grep -q '"tasks":\[{"id":0,"state":"RUNNING"'; then
      echo "Connector and task are RUNNING."
      exit 0
    fi
  fi
  sleep 2
done

echo "ERROR: Timed out waiting for connector ${CONNECTOR_NAME} to reach RUNNING." >&2
curl -sf "${CONNECT_URL}/connectors/${CONNECTOR_NAME}/status" >&2 || true
exit 1
