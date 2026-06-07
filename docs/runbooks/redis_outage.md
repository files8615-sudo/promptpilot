# Runbook: Redis Outage

**Severity**: P0 — Critical  
**Estimated Recovery Time**: 5–15 minutes

---

## Symptoms
- `redis.exceptions.ConnectionError` flooding application logs
- `BillingEnforcement` logging `"Redis unavailable — failing open"`
- WebSocket publisher falling back to polling
- Feature flag cache returning stale/default values

## Immediate Actions (First 2 Minutes)

### Step 1 — Verify the Outage Scope
```bash
redis-cli -h $REDIS_HOST ping
redis-cli -h $REDIS_SENTINEL_HOST --no-auth-warning -a $REDIS_PASSWORD sentinel masters
```

### Step 2 — Check Sentinel Failover Status
```bash
redis-cli -h $REDIS_SENTINEL_HOST sentinel failover mymaster
```
If Sentinel has promoted a replica, update `REDIS_HOST` env var in your secrets manager and perform a rolling pod restart.

### Step 3 — Activate Emergency Mode
Flip the following kill switches immediately via API or direct DB update:
```
kill_switch: websocket_broadcasting = DISABLED
kill_switch: telemetry_enrichment = DISABLED
kill_switch: memory_retrieval = DISABLED
```
This reduces Redis load during recovery, protecting critical billing paths.

## Recovery Validation
- [ ] `redis-cli ping` returns `PONG` from all nodes
- [ ] Consumer group lag returns to < 1000 via `redis-cli XLEN stream:events:internal`
- [ ] Billing enforcement Redis checks returning non-null in application logs
- [ ] Re-enable kill switches one at a time

## Post-Incident
- [ ] File incident report within 24 hours
- [ ] Audit Redis memory eviction policy (`maxmemory-policy allkeys-lru`)
- [ ] Confirm backup restore test scheduled within 7 days
