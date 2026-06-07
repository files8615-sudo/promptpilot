# Runbook: Billing Corruption / Spend Divergence

**Severity**: P0 — Critical  
**Estimated Recovery Time**: 30–90 minutes

---

## Symptoms
- `org_spend_tracking` total diverges from sum of `routing_outcomes_dataset.cost_usd`
- Tenant reports unexpected hard-stop despite budget available
- `provider_reconciliations.delta_usd` exceeds 5% threshold
- `budget:org:{id}` Redis counter shows negative value

## Immediate Actions

### Step 1 — Halt New Spend Accrual
```bash
# Activate emergency billing throttle kill switch
redis-cli SET kill_switch:billing_enforcement "EMERGENCY_HALT" EX 3600
```
This stops new cost accrual while preserving existing routes.

### Step 2 — Run Reconciliation Audit
```sql
SELECT 
    org_id,
    SUM(cost_usd) AS actual_spend,
    (SELECT spend_usd FROM org_spend_tracking WHERE org_id = r.org_id 
     AND billing_period = TO_CHAR(NOW(), 'YYYY-MM')) AS ledger_spend,
    SUM(cost_usd) - (SELECT spend_usd FROM org_spend_tracking 
     WHERE org_id = r.org_id AND billing_period = TO_CHAR(NOW(), 'YYYY-MM')) AS delta
FROM routing_outcomes_dataset r
WHERE routed_at > DATE_TRUNC('month', NOW())
GROUP BY org_id
HAVING ABS(SUM(cost_usd) - (SELECT spend_usd FROM org_spend_tracking 
    WHERE org_id = r.org_id AND billing_period = TO_CHAR(NOW(), 'YYYY-MM'))) > 0.01;
```

### Step 3 — Reset Redis Counter From Postgres Ground Truth
```bash
# For each affected org_id found above
redis-cli SET budget:org:{org_id} {correct_spend_value}
```

## Recovery Validation
- [ ] Delta between Redis counter and Postgres sum < $0.01
- [ ] No tenant incorrectly hard-stopped
- [ ] Kill switch disabled and billing flows resumed
- [ ] Reconciliation job re-run confirmed clean

## Post-Incident
- [ ] Audit idempotency keys for duplicate billing entries
- [ ] Review Lua atomic increment script for race conditions
- [ ] Schedule daily automated reconciliation alert
