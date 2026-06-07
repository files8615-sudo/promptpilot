# Runbook: Cost Explosion / Runaway Token Burn

**Severity**: P0 — Critical (Financial)  
**Estimated Recovery Time**: 2–10 minutes to contain

---

## Symptoms
- `token_anomaly_detector` alarm firing in PagerDuty
- Single tenant consuming > 10x their 7-day average within 1 hour
- `spend_forecasts.will_exceed_cap = true` with `days_until_cap = 0`
- Billing alert webhook for 95% threshold triggered

## Immediate Actions

### Step 1 — Identify the Runaway Session
```sql
SELECT tenant_id, org_id, COUNT(*) as requests, SUM(tokens_in + tokens_out) as total_tokens,
       SUM(cost_usd) as total_cost
FROM routing_outcomes_dataset
WHERE routed_at > NOW() - INTERVAL '1 hour'
GROUP BY tenant_id, org_id
ORDER BY total_cost DESC
LIMIT 10;
```

### Step 2 — Terminate Runaway Sessions
```bash
# Via admin API
curl -X POST https://api.yourdomain.com/api/v1/billing/enforce-throttle \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -d '{"org_id": "ORG_ID_HERE", "action": "hard_stop"}'
```

### Step 3 — Isolate via Safety Layer
```bash
# Elevate risk score to force isolation routing
redis-cli SET risk:score:TENANT_ID 100 EX 86400
```
This silently redirects them to `gpt-4o-mini` until manually reviewed.

## Recovery Validation
- [ ] Token burn rate in Grafana returning to tenant baseline
- [ ] Hard stop or throttle confirmed in `org_budget_caps`
- [ ] Tenant notified via budget alert webhook

## Post-Incident
- [ ] Investigate if abuse was automated (check request timestamps for < 100ms spacing)
- [ ] Add API key to watch list in `risk_scoring.py`
- [ ] Review `runaway_terminator.py` auto-trigger thresholds
