# Payment Infrastructure Runbooks

## Overview
This document covers the operational runbooks for the dual-gateway payment
infrastructure. Each runbook maps to a specific alert and includes diagnostic
steps, remediation, and rollback procedures.

---

## RB-001 — Double Debit Detected (`WalletDoubleDebitDetected`)

### Severity: SEV-1 — Page immediately

### Trigger
`wallet_double_debit_detected_total` counter increments > 0

### What it means
An idempotency key collision was detected. The system **prevented** the second
debit, but the first attempt may have resulted in an incorrect charge.

### Diagnosis
```bash
# 1. Find affected user from Prometheus label
kubectl logs -n universal-ai -l app=ai-saas-api --since=15m | \
  grep "DOUBLE_DEBIT\|WalletGuard.*IDEMPOTENT" | jq .

# 2. Query FinancialLedger for double entries
psql $DATABASE_URL -c "
  SELECT provider_payment_id, COUNT(*), SUM(gross_amount)
  FROM financial_ledger
  WHERE created_at > NOW() - INTERVAL '1 hour'
  GROUP BY provider_payment_id
  HAVING COUNT(*) > 1;
"

# 3. Check gateway for actual charge status
# Razorpay: https://dashboard.razorpay.com/app/payments/<payment_id>
# Stripe: https://dashboard.stripe.com/payments/<payment_intent_id>
```

### Remediation
1. If user was charged twice: issue refund via `POST /payments/refund`
2. If wallet credited twice: manually debit via `POST /admin/wallet/adjust`
3. Identify root cause in idempotency key generation
4. File incident report within 2 hours

### Rollback
No code rollback needed — issue refund only if actual overcharge confirmed.

---

## RB-002 — Reconciliation Mismatch (`PaymentReconciliationMismatch`)

### Severity: SEV-1

### Trigger
`payment_reconciliation_mismatches_total` > 0

### Diagnosis
```bash
# 1. Get latest reconciliation report
psql $DATABASE_URL -c "
  SELECT report_json
  FROM reconciliation_runs
  ORDER BY run_at DESC
  LIMIT 1;
" | python -m json.tool

# 2. Find specific mismatched payment IDs
psql $DATABASE_URL -c "
  SELECT id, provider_payment_id, gross_amount, provider, created_at
  FROM financial_ledger
  WHERE created_at > NOW() - INTERVAL '3 days'
  ORDER BY created_at DESC;
"

# 3. Run single-payment reconciliation for specific ID
curl -X POST https://api.internal/payments/reconcile/<payment_id>?provider=razorpay \
  -H "Authorization: Bearer $ADMIN_TOKEN"
```

### Remediation
1. Compare DB `gross_amount` vs gateway amount
2. If DB > gateway: potential data entry error — investigate payment flow
3. If DB < gateway: user was undercredited — run `confirm_payment` manually
4. Update `financial_ledger` only via append-only correction entries

---

## RB-003 — Payment DLQ Non-Empty (`PaymentDLQNonEmpty`)

### Severity: SEV-1

### Trigger
`payment_dlq_size` > 0 (payments in `payment:retry:dlq` Redis key)

### Diagnosis
```bash
# 1. Inspect DLQ contents
kubectl exec -n universal-ai deployment/redis-master -- \
  redis-cli ZRANGE payment:retry:dlq 0 -1 WITHSCORES | head -50

# 2. Check gateway status for these payment IDs
# Each entry has payment_id, user_id, amount, reason

# 3. Check gateway health
curl https://api.internal/payments/health
```

### Remediation Options
1. **Gateway temporarily down**: Re-enqueue after gateway recovery
   ```bash
   # Move from DLQ back to retry queue
   kubectl exec -n universal-ai deployment/redis-master -- \
     redis-cli ZRANGEBYSCORE payment:retry:dlq 0 +inf
   # Then re-enqueue manually via admin endpoint
   ```
2. **Invalid payment ID**: Mark as resolved, notify user, issue manual credit
3. **Systematic gateway failure**: Escalate to gateway vendor support

---

## RB-004 — SLO Fast Burn (`SLOFastBurn`)

### Severity: SEV-2

### Trigger
`slo_burn_rate_1h > 14.4` for any SLO

### Diagnosis
```bash
# 1. Check SLO dashboard
curl https://api.internal/admin/slo | jq .

# 2. Find which SLO is burning
kubectl exec -n universal-ai deployment/prometheus -- \
  promtool query instant 'http://localhost:9090' 'slo_burn_rate_1h > 5'

# 3. Correlate with error logs
kubectl logs -n universal-ai -l app=ai-saas-api --since=1h | \
  grep '"severity":"ERROR"' | jq '.event_type' | sort | uniq -c | sort -rn
```

### Remediation
1. Identify which specific operations are failing
2. If infrastructure issue: `kubectl rollout undo deployment/ai-saas-api`
3. If database issue: check PgBouncer stats, connection pool exhaustion
4. If provider issue: flip to backup provider via feature flag

### Rollback Procedure
```bash
# Roll back API deployment
kubectl rollout undo deployment/ai-saas-api -n universal-ai

# Verify rollout
kubectl rollout status deployment/ai-saas-api -n universal-ai

# Check health
kubectl get pods -n universal-ai -l app=ai-saas-api
```

---

## RB-005 — Webhook Signature Failures (`WebhookSignatureFailureSpike`)

### Severity: SEV-2

### Trigger
`rate(webhook_verify_failure_total[5m]) > 0.1`

### Possible Causes
1. Webhook secret was rotated but Kubernetes Secret not updated
2. Replay attack — someone sending stale/forged webhooks
3. Provider sent malformed payload (content-type issue)

### Diagnosis
```bash
# 1. Check current webhook secret in Kubernetes
kubectl get secret razorpay-credentials -n universal-ai -o jsonpath='{.data.webhook-secret}' | base64 -d

# 2. Compare with provider dashboard
# Razorpay: https://dashboard.razorpay.com/app/webhooks
# Stripe: https://dashboard.stripe.com/webhooks

# 3. Check failure logs
kubectl logs -n universal-ai -l app=ai-saas-api --since=30m | \
  grep '"event_type":"webhook.verify.failed"' | head -20 | jq .
```

### Remediation
**Secret rotation** (zero-downtime):
```bash
# 1. Add new secret as RAZORPAY_WEBHOOK_SECRET_NEW
# 2. Deploy — both old and new secrets will be accepted (15-min overlap)
kubectl create secret generic razorpay-credentials \
  --from-literal=webhook-secret=NEW_SECRET \
  -n universal-ai --dry-run=client -o yaml | kubectl apply -f -

# 3. After 15 min, remove old secret reference
```

---

## RB-006 — Database Connection Pool Exhaustion

### Severity: SEV-2

### Trigger
`pg_stat_activity_count / pg_stat_activity_max_conn > 0.80`

### Diagnosis
```bash
# 1. Current connection count
psql $DATABASE_URL -c "
  SELECT COUNT(*), state, wait_event_type
  FROM pg_stat_activity
  GROUP BY state, wait_event_type
  ORDER BY COUNT(*) DESC;
"

# 2. Long-running queries
psql $DATABASE_URL -c "
  SELECT pid, now() - query_start AS duration, query
  FROM pg_stat_activity
  WHERE state = 'active' AND now() - query_start > INTERVAL '5 seconds'
  ORDER BY duration DESC;
"

# 3. PgBouncer stats
kubectl exec -n universal-ai deployment/pgbouncer -- \
  psql -p 6432 pgbouncer -c "SHOW POOLS;"
```

### Remediation
1. Kill long-running queries if safe
2. Scale down non-critical worker replicas temporarily
3. Increase PgBouncer pool size if this is systematic

---

## Rollback Procedures

### API Server Rollback (Zero-Downtime)
```bash
# Roll back to previous version
kubectl rollout undo deployment/ai-saas-api -n universal-ai

# Check health immediately
kubectl rollout status deployment/ai-saas-api -n universal-ai --timeout=120s

# Verify /health endpoint
curl -f https://api.internal/health
```

### Database Migration Rollback
```bash
# Run Alembic downgrade
kubectl exec -n universal-ai deployment/ai-saas-api -- \
  alembic downgrade 0004_financial_ledger_indexes

# Verify tables
psql $DATABASE_URL -c "\dt payment_*"
```

### Worker Rollback
```bash
# Payment workers
kubectl rollout undo deployment/payment-workers -n universal-ai
kubectl rollout status deployment/payment-workers -n universal-ai

# Verify Redis consumer group rebalance
kubectl exec -n universal-ai deployment/redis-master -- \
  redis-cli XINFO GROUPS billing:events
```

### Emergency: Disable Gateway (Route All to Fallback)
```bash
# Set feature flag to force all payments to specific gateway
kubectl set env deployment/ai-saas-api \
  FORCE_PAYMENT_GATEWAY=stripe \
  -n universal-ai

# Or via Redis feature flag (immediate, no deploy)
kubectl exec -n universal-ai deployment/redis-master -- \
  redis-cli SET "feature:force_stripe" "1" EX 3600
```

---

## Escalation Matrix

| Alert | SEV | First Response | Escalation (if not resolved 30m) |
|---|---|---|---|
| WalletDoubleDebitDetected | 1 | On-call engineer | Engineering lead + Finance |
| PaymentReconciliationMismatch | 1 | On-call engineer | CFO notification |
| PaymentDLQNonEmpty | 1 | On-call engineer | Payment team lead |
| SLOFastBurn | 2 | On-call engineer | Engineering lead |
| WebhookSignatureFailureSpike | 2 | On-call engineer | Security team |
| SLOBreached | 2 | Engineering lead | VP Engineering |
| PaymentRetryQueueDeep | 3 | Next business day | — |
| SLOSlowBurn | 3 | Next business day | — |
