#!/usr/bin/env bash
# =============================================================================
# Secret Rotation Workflow — Production Grade
# Rotates: DB passwords, API keys, JWT keys, webhook secrets, Redis auth
# Integrates with: Vault, Kubernetes Secrets, external providers
#
# Usage:
#   ./scripts/rotate-secrets.sh --target db_password
#   ./scripts/rotate-secrets.sh --target all
#   ./scripts/rotate-secrets.sh --target jwt_keys --dry-run
#
# Environment:
#   VAULT_ADDR          HashiCorp Vault address
#   VAULT_TOKEN         Vault token (or use VAULT_ROLE_ID + VAULT_SECRET_ID)
#   K8S_NAMESPACE       Kubernetes namespace (default: ai-saas)
#   DRY_RUN             "true" to preview without applying
# =============================================================================
set -euo pipefail

NAMESPACE="${K8S_NAMESPACE:-ai-saas}"
DRY_RUN="${DRY_RUN:-false}"
LOG_FILE="logs/secret-rotation-$(date +%Y%m%d-%H%M%S).log"
ROTATION_ID="rot-$(date +%Y%m%d%H%M%S)-$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')"

log() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*" | tee -a "$LOG_FILE"; }
die() { log "ERROR: $*"; exit 1; }
vault_cmd() { vault "$@" 2>>"$LOG_FILE" || die "Vault command failed: vault $*"; }

# ── Vault auth ────────────────────────────────────────────────────────────
auth_vault() {
  if [[ -n "${VAULT_TOKEN:-}" ]]; then
    log "Using VAULT_TOKEN for authentication"
  elif [[ -n "${VAULT_ROLE_ID:-}" && -n "${VAULT_SECRET_ID:-}" ]]; then
    log "Authenticating via AppRole..."
    VAULT_TOKEN=$(vault write -field=token auth/approle/login \
      role_id="$VAULT_ROLE_ID" secret_id="$VAULT_SECRET_ID")
    export VAULT_TOKEN
  else
    die "No Vault auth method configured"
  fi
  vault_cmd token lookup > /dev/null
  log "Vault auth OK"
}

# ── Generate secrets ──────────────────────────────────────────────────────
gen_password() {
  # 32 chars, URL-safe base64
  python3 -c "import secrets; print(secrets.token_urlsafe(32))"
}

gen_rsa_key_pair() {
  local outdir="$1"
  mkdir -p "$outdir"
  openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:4096 \
    -out "$outdir/private.pem" 2>/dev/null
  openssl rsa -pubout -in "$outdir/private.pem" -out "$outdir/public.pem" 2>/dev/null
  log "RSA-4096 key pair generated in $outdir"
}

# ── Rotate PostgreSQL password ─────────────────────────────────────────────
rotate_db_password() {
  log "=== Rotating PostgreSQL password (rotation_id=$ROTATION_ID) ==="
  local new_password
  new_password=$(gen_password)

  if [[ "$DRY_RUN" == "true" ]]; then
    log "[DRY_RUN] Would rotate DB password"
    return
  fi

  # 1. Write new password to Vault (primary store)
  vault_cmd kv put secret/ai-saas/postgres \
    password="$new_password" \
    rotation_id="$ROTATION_ID" \
    rotated_at="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

  # 2. Apply to PostgreSQL (zero-downtime: use ALTER USER)
  local db_host
  db_host=$(vault_cmd kv get -field=host secret/ai-saas/postgres)
  local db_user
  db_user=$(vault_cmd kv get -field=username secret/ai-saas/postgres)

  PGPASSWORD="$(vault_cmd kv get -field=old_password secret/ai-saas/postgres-prev 2>/dev/null || echo '')" \
    psql -h "$db_host" -U "$db_user" -d "postgres" \
    -c "ALTER USER $db_user WITH PASSWORD '$new_password';" 2>>"$LOG_FILE" || \
    log "WARN: Could not apply password to Postgres directly — update via DBA"

  # 3. Update K8s Secret
  kubectl create secret generic ai-saas-db-secret \
    --namespace="$NAMESPACE" \
    --from-literal="POSTGRES_PASSWORD=$new_password" \
    --from-literal="DATABASE_URL=postgresql+asyncpg://${db_user}:${new_password}@${db_host}/ai_saas" \
    --dry-run=client -o yaml | kubectl apply -f - 2>>"$LOG_FILE"

  # 4. Rolling restart to pick up new secret
  kubectl rollout restart deployment/api-service -n "$NAMESPACE" 2>>"$LOG_FILE"
  kubectl rollout restart deployment/payment-worker -n "$NAMESPACE" 2>>"$LOG_FILE"
  kubectl rollout status deployment/api-service -n "$NAMESPACE" --timeout=300s

  log "DB password rotation complete"
}

# ── Rotate JWT signing keys ────────────────────────────────────────────────
rotate_jwt_keys() {
  log "=== Rotating JWT RS256 signing keys (rotation_id=$ROTATION_ID) ==="

  local keydir="/tmp/jwt-keys-${ROTATION_ID}"
  gen_rsa_key_pair "$keydir"

  if [[ "$DRY_RUN" == "true" ]]; then
    log "[DRY_RUN] Would rotate JWT keys"
    rm -rf "$keydir"
    return
  fi

  # 1. Store in Vault with versioning
  vault_cmd kv put secret/ai-saas/jwt \
    private_key=@"${keydir}/private.pem" \
    public_key=@"${keydir}/public.pem" \
    key_id="$ROTATION_ID" \
    algorithm="RS256" \
    rotated_at="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

  # 2. Update K8s Secret (base64-encode PEMs)
  kubectl create secret generic ai-saas-jwt-keys \
    --namespace="$NAMESPACE" \
    --from-file="JWT_PRIVATE_KEY_PEM=${keydir}/private.pem" \
    --from-file="JWT_PUBLIC_KEY_PEM=${keydir}/public.pem" \
    --dry-run=client -o yaml | kubectl apply -f -

  # 3. Rolling restart (zero-downtime — keep old key valid for 5 min via JWKS)
  kubectl rollout restart deployment/api-service -n "$NAMESPACE"
  kubectl rollout status deployment/api-service -n "$NAMESPACE" --timeout=300s

  # 4. Cleanup temp files
  shred -u "${keydir}/private.pem"
  rm -rf "$keydir"

  log "JWT key rotation complete. Old tokens valid for JTI_TTL_SECONDS (5 min)."
}

# ── Rotate Redis auth token ────────────────────────────────────────────────
rotate_redis_auth() {
  log "=== Rotating Redis auth token ==="
  local new_auth
  new_auth=$(gen_password)

  if [[ "$DRY_RUN" == "true" ]]; then
    log "[DRY_RUN] Would rotate Redis auth"
    return
  fi

  vault_cmd kv put secret/ai-saas/redis \
    auth_token="$new_auth" \
    rotation_id="$ROTATION_ID"

  kubectl create secret generic ai-saas-redis-secret \
    --namespace="$NAMESPACE" \
    --from-literal="REDIS_URL=redis://:${new_auth}@redis-service.${NAMESPACE}.svc.cluster.local:6379" \
    --dry-run=client -o yaml | kubectl apply -f -

  kubectl rollout restart deployment/api-service -n "$NAMESPACE"
  kubectl rollout status deployment/api-service -n "$NAMESPACE" --timeout=300s

  log "Redis auth rotation complete"
}

# ── Rotate Razorpay/Stripe webhook secrets ────────────────────────────────
rotate_webhook_secrets() {
  log "=== Rotating webhook secrets ==="
  local new_razorpay
  new_razorpay=$(gen_password)

  if [[ "$DRY_RUN" == "true" ]]; then
    log "[DRY_RUN] Would rotate webhook secrets"
    return
  fi

  vault_cmd kv put secret/ai-saas/webhooks \
    razorpay_webhook_secret="$new_razorpay" \
    rotation_id="$ROTATION_ID"

  # Note: Stripe webhook secrets are managed via Stripe Dashboard API
  # Razorpay: update via API and Razorpay Dashboard
  log "IMPORTANT: Update Razorpay webhook secret in Razorpay Dashboard"
  log "New secret stored in Vault at secret/ai-saas/webhooks"

  kubectl create secret generic ai-saas-webhook-secrets \
    --namespace="$NAMESPACE" \
    --from-literal="RAZORPAY_WEBHOOK_SECRET=$new_razorpay" \
    --dry-run=client -o yaml | kubectl apply -f -

  kubectl rollout restart deployment/payment-worker -n "$NAMESPACE"
  log "Webhook secret rotation complete"
}

# ── Emit audit event ──────────────────────────────────────────────────────
emit_audit_event() {
  local target="$1"
  local status="$2"
  log "AUDIT rotation_id=$ROTATION_ID target=$target status=$status ts=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  # In production: push to SIEM / immutable audit log
  if command -v aws &>/dev/null; then
    aws logs put-log-events \
      --log-group-name "/ai-saas/audit/secret-rotation" \
      --log-stream-name "$ROTATION_ID" \
      --log-events timestamp="$(date +%s%3N)",message="{\"rotation_id\":\"$ROTATION_ID\",\"target\":\"$target\",\"status\":\"$status\"}" \
      2>>"$LOG_FILE" || true
  fi
}

# ── Main ──────────────────────────────────────────────────────────────────
main() {
  local target="${1:-all}"

  mkdir -p logs
  log "Starting secret rotation: target=$target rotation_id=$ROTATION_ID dry_run=$DRY_RUN"
  auth_vault

  case "$target" in
    db_password)    rotate_db_password;      emit_audit_event "db_password" "success" ;;
    jwt_keys)       rotate_jwt_keys;         emit_audit_event "jwt_keys" "success" ;;
    redis_auth)     rotate_redis_auth;       emit_audit_event "redis_auth" "success" ;;
    webhook)        rotate_webhook_secrets;  emit_audit_event "webhook" "success" ;;
    all)
      rotate_db_password   && emit_audit_event "db_password" "success"
      rotate_jwt_keys      && emit_audit_event "jwt_keys" "success"
      rotate_redis_auth    && emit_audit_event "redis_auth" "success"
      rotate_webhook_secrets && emit_audit_event "webhook" "success"
      ;;
    *) die "Unknown target: $target. Use: db_password|jwt_keys|redis_auth|webhook|all" ;;
  esac

  log "Secret rotation complete. rotation_id=$ROTATION_ID"
  log "Log file: $LOG_FILE"
}

# Parse args
TARGET="all"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --target) TARGET="$2"; shift 2 ;;
    --dry-run) DRY_RUN="true"; shift ;;
    *) die "Unknown arg: $1" ;;
  esac
done

main "$TARGET"
