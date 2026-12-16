#!/usr/bin/env bash
set -euo pipefail

ENV_FILE=".env"
EXAMPLE_FILE=".env.example"

if [[ ! -f "$EXAMPLE_FILE" ]]; then
  echo "Missing $EXAMPLE_FILE" >&2
  exit 1
fi

touch "$ENV_FILE"
chmod 600 "$ENV_FILE"

gen_secret() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex 16
  else
    python3 -c "import secrets; print(secrets.token_hex(16))"
  fi
}

declare -A EXISTING
while IFS='=' read -r k v; do
  [[ -z "$k" || "$k" =~ ^# ]] && continue
  EXISTING["$k"]="$v"
done < "$ENV_FILE"

add_var() {
  local key="$1"
  local val="$2"
  if [[ -z "${EXISTING[$key]:-}" ]]; then
    echo "${key}=${val}" >> "$ENV_FILE"
    EXISTING["$key"]="$val"
  fi
}

while IFS='=' read -r k v; do
  [[ -z "$k" || "$k" =~ ^# ]] && continue
  # LLM_API_KEY and LLM_MODEL belong in .llm.env, never generated into .env
  if [[ "$k" == "LLM_API_KEY" || "$k" == "LLM_MODEL" ]]; then
    continue
  fi
  add_var "$k" "$(gen_secret)"
done < "$EXAMPLE_FILE"

# Additional compose runtime variables not listed in .env.example
add_var "MINIO_ROOT_USER" "minioadmin"
add_var "ADMIN_PASSWORD" "$(gen_secret)"
add_var "CLICKHOUSE_PASSWORD" "$(gen_secret)"
add_var "REDIS_PASSWORD" "$(gen_secret)"
add_var "LANGFUSE_ENCRYPTION_KEY" "$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
add_var "LANGFUSE_INIT_PROJECT_PUBLIC_KEY" "pk-lf-$(gen_secret | cut -c1-16)"
add_var "LANGFUSE_INIT_PROJECT_SECRET_KEY" "sk-lf-$(gen_secret | cut -c1-16)"

mkdir -p .work
chmod 700 .work
qdrant_key="$(grep -E '^QDRANT_API_KEY=' "$ENV_FILE" | head -n1 | cut -d'=' -f2-)"
printf '%s' "$qdrant_key" > .work/qdrant_api_key
chmod 600 .work/qdrant_api_key

litellm_key="$(grep -E '^LITELLM_MASTER_KEY=' "$ENV_FILE" | head -n1 | cut -d'=' -f2-)"
printf '%s' "$litellm_key" > .work/litellm_master_key
chmod 600 .work/litellm_master_key

chmod 600 "$ENV_FILE"
echo "Initialized $ENV_FILE safely (chmod 600). Put LLM_API_KEY and LLM_MODEL in .llm.env."
