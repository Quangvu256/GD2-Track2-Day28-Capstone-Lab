#!/usr/bin/env bash
set -euo pipefail

CONNECT_URL="${DEBEZIUM_CONNECT_URL:-http://connect:8083}"
DEBEZIUM_PW="${DEBEZIUM_DB_PASSWORD:-dev_debezium_pw}"

echo "Waiting for Debezium Connect at ${CONNECT_URL}..."
for i in $(seq 1 30); do
  if curl -sf "${CONNECT_URL}/connectors" >/dev/null 2>&1; then
    break
  fi
  sleep 2
done

cat <<EOF > /tmp/connector-config.json
{
  "connector.class": "io.debezium.connector.postgresql.PostgresConnector",
  "tasks.max": "1",
  "database.hostname": "postgres",
  "database.port": "5432",
  "database.user": "debezium",
  "database.password": "${DEBEZIUM_PW}",
  "database.dbname": "capstone",
  "topic.prefix": "day28",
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

echo "Registering Debezium connector day28-postgres-cdc..."
curl -sf -X PUT \
  -H "Content-Type: application/json" \
  --data @/tmp/connector-config.json \
  "${CONNECT_URL}/connectors/day28-postgres-cdc/config"

echo ""
echo "Connector registered successfully."
