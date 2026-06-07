---
# Game-Day Runbook
# All scenarios, validation, rollback procedures

## OVERVIEW
Game-Day simulations test production failure modes without impacting live traffic.
Each scenario follows: INJECT → DETECT → RECOVER → VALIDATE → REPORT.

## EXECUTION

```bash
# Run a single scenario
python -m chaos.game_day_runner redis_outage

# Run all scenarios
python -m chaos.game_day_runner all

# Available scenarios
redis_outage          | postgres_failover | webhook_replay_flood
provider_outage       | websocket_desync  | stuck_reservations
queue_corruption      | regional_isolation | cache_poisoning
```

---

## SCENARIO: redis_outage

**Inject:** Connection to Redis forced to timeout (port 16379 unreachable).  
**Detect Targets:**
- Primary Redis still serves billing/wallet (circuit breaker)
- API returns 200/206 (degraded mode), not 500
- Billing outbox has zero failed events

**Recovery SLA:** < 30 seconds automatic reconnect.  
**Rollback:** None required (isolated connection pool).  
**Alert fired:** `circuit_breaker_state == 2` for Redis adapter.

---

## SCENARIO: postgres_failover

**Inject:** Simulate DB connection pool exhaustion / timeout.  
**Detect Targets:**
- Billing outbox persists all events (Redis Streams as buffer)
- Wallets show no negative balances
- DB reconnects within 60s

**Recovery SLA:** < 60 seconds.  
**Rollback:** Auto (connection pool retry with exponential backoff).  
**Alert fired:** `billing_event_bus_pending_messages > 1000`.

---

## SCENARIO: webhook_replay_flood

**Inject:** 100 identical webhook events with same idempotency key.  
**Detect Targets:**
- Only 1 credit applied (dedup key in Redis)
- No duplicate ledger entries

**Recovery SLA:** Immediate (idempotency key TTL=24h).  
**Rollback:** Delete test idempotency key from Redis.

---

## SCENARIO: provider_outage

**Inject:** Provider flag set to disabled in Redis routing table.  
**Detect Targets:**
- Circuit breaker opens within 5 failed requests
- Fallback provider receives traffic within 10s
- No 500 errors to end users

**Recovery SLA:** < 10 seconds failover.  
**Rollback:** `redis.delete("chaos:provider_disabled:openai:{run_id}")`.

---

## SCENARIO: websocket_desync

**Inject:** Desync event published to ws:chaos stream.  
**Detect Targets:**
- WS sync recovery message published within 5s
- No client reconnection storms

**Recovery SLA:** < 5 seconds resync.  
**Rollback:** None required.

---

## SCENARIO: stuck_reservations

**Inject:** Token reservation created with past `expires_at`.  
**Detect Targets:**
- Cleanup job cancels reservation within 5 minutes
- No wallet balance locked indefinitely

**Recovery SLA:** Cleanup job runs every 5 minutes.  
**Rollback:** `DELETE FROM token_reservations WHERE reservation_id LIKE 'chaos_%'`.

---

## SCENARIO: queue_corruption

**Inject:** Malformed JSON message written to billing:events stream.  
**Detect Targets:**
- DLQ consumer routes message to billing:events:dlq
- Main consumer continues processing valid messages

**Recovery SLA:** DLQ routing < 30 seconds.  
**Rollback:** Trim DLQ of chaos entries.

---

## SCENARIO: regional_isolation

**Inject:** us-east-1 marked as isolated in Redis.  
**Detect Targets:**
- Traffic routed to eu-west-1 within 30 seconds
- No request loss during isolation

**Recovery SLA:** < 30 seconds reroute.  
**Rollback:** `redis.delete("region:isolated:us-east-1:{run_id}")`.

---

## SCENARIO: cache_poisoning

**Inject:** Malformed/poisoned value written to semantic cache.  
**Detect Targets:**
- Cache reader detects `chaos=True` flag and rejects entry
- No poisoned response returned to user

**Recovery SLA:** Immediate (schema validation on cache read).  
**Rollback:** `redis.delete(poison_key)`.

---

## ROLLBACK PROCEDURES (Emergency)

```bash
# Flush all chaos keys
redis-cli --scan --pattern 'chaos:*' | xargs redis-cli del

# Reset circuit breakers
python reset_circuits.py

# Cancel all stuck reservations
psql $DATABASE_URL -c "UPDATE token_reservations SET status='cancelled' WHERE expires_at < NOW() AND status='pending'"

# Drain DLQ for investigation
redis-cli XRANGE billing:events:dlq - + COUNT 100
```

---

## POST-GAME-DAY CHECKLIST

- [ ] All scenarios PASS
- [ ] Recovery times within SLA
- [ ] No billing data lost
- [ ] No wallet balance corrupted
- [ ] Slack report posted
- [ ] Results persisted to `game_day_results` table
- [ ] Runbook updated with findings
