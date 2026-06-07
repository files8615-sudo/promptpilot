#!/usr/bin/env bash
# ────────────────────────────────────────────────────────────────
# Vault Bootstrap Script — Run ONCE after initial cluster deployment
# ────────────────────────────────────────────────────────────────
# This script configures Vault with:
#   1. Kubernetes auth method (pods authenticate via SA tokens)
#   2. Database secrets engine (dynamic, short-lived PG credentials)
#   3. KV-v2 secrets engine (API keys, JWT secrets)
#   4. Policies for each workload
# ────────────────────────────────────────────────────────────────
set -euo pipefail

VAULT_ADDR=${VAULT_ADDR:-"https://vault.vault-system.svc.cluster.local:8200"}
VAULT_TOKEN=${VAULT_TOKEN:?'Set VAULT_TOKEN to the root/admin token'}
PG_HOST=${PG_HOST:?'Set PG_HOST to the Cloud SQL private IP'}
PG_ADMIN_PASSWORD=${PG_ADMIN_PASSWORD:?'Set PG_ADMIN_PASSWORD'}

export VAULT_ADDR VAULT_TOKEN
export VAULT_SKIP_VERIFY=false   # Always verify TLS in production

echo "=== 1. Enable Kubernetes Auth Method ==="
vault auth enable kubernetes || true

vault write auth/kubernetes/config \
  kubernetes_host="https://kubernetes.default.svc.cluster.local:443" \
  kubernetes_ca_cert=@/var/run/secrets/kubernetes.io/serviceaccount/ca.crt \
  token_reviewer_jwt="$(cat /var/run/secrets/kubernetes.io/serviceaccount/token)"

echo "=== 2. Enable Database Secrets Engine (Dynamic PG Credentials) ==="
vault secrets enable database || true

# Register the PostgreSQL connection
vault write database/config/prompt-intel-db \
  plugin_name=postgresql-database-plugin \
  allowed_roles="api-role,worker-role,readonly-role" \
  connection_url="postgresql://{{username}}:{{password}}@${PG_HOST}:5432/prompt_intel?sslmode=verify-full" \
  username="vault-admin" \
  password="${PG_ADMIN_PASSWORD}"

# API role: read/write access, 1-hour TTL, max 24h
vault write database/roles/api-role \
  db_name=prompt-intel-db \
  creation_statements="
    CREATE ROLE \"{{name}}\" WITH LOGIN PASSWORD '{{password}}' VALID UNTIL '{{expiration}}';
    GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO \"{{name}}\";
    GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO \"{{name}}\";
  " \
  revocation_statements="DROP ROLE IF EXISTS \"{{name}}\";" \
  default_ttl="1h" \
  max_ttl="24h"

# Worker role: same permissions
vault write database/roles/worker-role \
  db_name=prompt-intel-db \
  creation_statements="
    CREATE ROLE \"{{name}}\" WITH LOGIN PASSWORD '{{password}}' VALID UNTIL '{{expiration}}';
    GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO \"{{name}}\";
    GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO \"{{name}}\";
  " \
  revocation_statements="DROP ROLE IF EXISTS \"{{name}}\";" \
  default_ttl="1h" \
  max_ttl="12h"

# Readonly role: for analytics queries
vault write database/roles/readonly-role \
  db_name=prompt-intel-db \
  creation_statements="
    CREATE ROLE \"{{name}}\" WITH LOGIN PASSWORD '{{password}}' VALID UNTIL '{{expiration}}';
    GRANT SELECT ON ALL TABLES IN SCHEMA public TO \"{{name}}\";
  " \
  revocation_statements="DROP ROLE IF EXISTS \"{{name}}\";" \
  default_ttl="30m" \
  max_ttl="4h"

echo "=== 3. Enable KV-v2 for Static Secrets ==="
vault secrets enable -path=secret kv-v2 || true

# Write static secrets (populated once, rotated via Vault UI/CLI)
vault kv put secret/prompt-intel/production \
  JWT_SECRET="CHANGE_ME_IN_PRODUCTION" \
  GROQ_API_KEY="" \
  OPENAI_API_KEY="" \
  ANTHROPIC_API_KEY="" \
  GOOGLE_AI_API_KEY="" \
  SUPABASE_URL="" \
  SUPABASE_ANON_KEY="" \
  REDIS_QUEUE_URL="redis://QUEUE_HOST:6379/0" \
  REDIS_CACHE_URL="redis://CACHE_HOST:6379/0"

echo "=== 4. Create Vault Policies ==="

# API policy: read dynamic DB creds + static secrets
vault policy write prompt-api - <<'EOF'
# Dynamic database credentials (short-lived, auto-rotated)
path "database/creds/api-role" {
  capabilities = ["read"]
}

# Static secrets (LLM API keys, JWT, Redis URLs)
path "secret/data/prompt-intel/production" {
  capabilities = ["read"]
}

# Allow token renewal
path "auth/token/renew-self" {
  capabilities = ["update"]
}

path "auth/token/lookup-self" {
  capabilities = ["read"]
}
EOF

# Worker policy
vault policy write prompt-worker - <<'EOF'
path "database/creds/worker-role" {
  capabilities = ["read"]
}

path "secret/data/prompt-intel/production" {
  capabilities = ["read"]
}

path "auth/token/renew-self" {
  capabilities = ["update"]
}
EOF

echo "=== 5. Create Kubernetes Auth Roles ==="

# Bind the API service account to the Vault policy
vault write auth/kubernetes/role/prompt-api \
  bound_service_account_names=prompt-api-sa \
  bound_service_account_namespaces=prompt-intel \
  policies=prompt-api \
  ttl=1h

vault write auth/kubernetes/role/prompt-worker \
  bound_service_account_names=prompt-worker-sa \
  bound_service_account_namespaces=prompt-intel \
  policies=prompt-worker \
  ttl=1h

echo "=== Vault bootstrap complete ==="
echo "Dynamic DB credentials will be issued per-pod at start time."
echo "Credentials expire automatically and are revoked when the pod terminates."
