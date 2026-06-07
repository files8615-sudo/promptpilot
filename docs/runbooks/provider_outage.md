# Runbook: Provider Outage (OpenAI / Anthropic / Gemini)

**Severity**: P1 — High  
**Estimated Recovery Time**: Automatic (circuit breaker) or 10–30 min manual

---

## Symptoms
- Provider health checks returning 5xx in `provider_health_snapshots`
- Circuit breaker state flipped to `OPEN` in Redis (`failover:prov:{provider_id}`)
- Escalation rate spike visible in Grafana routing dashboard
- Tenant error rate rising above SLO threshold

## Immediate Actions

### Step 1 — Identify the Failing Provider
```bash
curl -H "Authorization: Bearer $ADMIN_TOKEN" \
  https://api.yourdomain.com/api/v1/insights/provider-health
```

### Step 2 — Verify Automatic Failover Activated
Check the routing logs for `routing_mode: failover`. If the circuit breaker fired correctly, no manual intervention is needed. Monitor escalation rate for 5 minutes.

### Step 3 — Manual Freeze (If Breaker Did Not Trip)
```bash
# Force-freeze provider in Redis
redis-cli SET failover:prov:openai "OPEN" EX 300
```

### Step 4 — Notify Affected Tenants (If SLA Breached)
Use the incident transparency webhook system to push status updates.

## Recovery Validation
- [ ] Provider returning 2xx on health probe endpoint
- [ ] Redis circuit breaker key expired or manually reset to `CLOSED`
- [ ] Routing outcomes showing primary provider selected again
- [ ] Escalation rate in Grafana returning to baseline

## Post-Incident
- [ ] Run `digital_twin.py` simulation with provider degraded at 50% to validate future resilience
- [ ] Verify `provider_failure_predictions` model was updated
