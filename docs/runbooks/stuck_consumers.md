# Runbook: Stuck Redis Stream Consumers / Consumer Lag

**Severity**: P1 — High  
**Estimated Recovery Time**: 5–20 minutes

---

## Symptoms
- `XLEN stream:events:internal` growing unboundedly
- Grafana `Redis Stream Lag` dashboard showing lag > 10,000
- `billing_workers` or `telemetry_ingestor` not ACKing messages
- PEL (Pending Entries List) growing in `XPENDING` output

## Immediate Actions

### Step 1 — Check Consumer Group Status
```bash
redis-cli XINFO GROUPS stream:events:internal
redis-cli XPENDING stream:events:internal billing-consumer-group - + 100
```

### Step 2 — Check Worker Pod Health
```bash
kubectl get pods -n production | grep worker
kubectl logs -f deployment/billing-worker --tail=100
```

### Step 3 — Claim Stuck Messages (If Workers Are Dead)
```bash
# Re-claim messages pending for > 5 minutes to a healthy consumer
redis-cli XAUTOCLAIM stream:events:internal billing-consumer-group consumer-0 300000 0-0 COUNT 100
```

### Step 4 — If Lag Is Unrecoverable — Trim and Reset
```bash
# Trim oldest entries, forcing consumers to start fresh
# WARNING: Only use if events are safely idempotent/replayable
redis-cli XTRIM stream:events:internal MAXLEN 50000
```

## Recovery Validation
- [ ] `XLEN` of stream returning to < 1000
- [ ] `XPENDING` shows 0 stuck messages
- [ ] Worker pods showing healthy in Kubernetes
- [ ] Grafana lag metric recovering

## Post-Incident
- [ ] Review DLQ (Dead Letter Queue) for failed events
- [ ] Confirm `_handle_event` retry logic caps at 3 attempts
- [ ] Add `consumer_lag > 5000` alarm to PagerDuty
