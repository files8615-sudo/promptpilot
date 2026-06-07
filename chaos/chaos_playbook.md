# Chaos Engineering Playbook

This document details the chaos engineering scenarios implemented in the platform, their expected impact, validation checks, and manual rollback procedures if automated rollback fails.

## Scenario 1: Redis Outage (`redis_outage`)
- **Rationale:** Redis is central to routing, rate limiting, and cache. We must ensure the platform fails gracefully when Redis is down.
- **Expected Impact:** API returns degraded mode (206) or limits functionality, but doesn't crash. Circuit breakers should open.
- **Rollback:** Restore Redis connectivity. Flush circuit breaker state if stuck open.

## Scenario 2: PostgreSQL Failover (`postgres_failover`)
- **Rationale:** DB primary failure can cause transient connection drops.
- **Expected Impact:** Billing outbox survives and wallet balances remain consistent (no double-spend).
- **Rollback:** Reconnect DB. Manually verify `billing_outbox` for stuck 'processing' states.

## Scenario 3: Webhook Replay Flood (`webhook_replay_flood`)
- **Rationale:** External providers can resend webhooks rapidly.
- **Expected Impact:** Idempotency keys should prevent duplicate processing.
- **Rollback:** None needed (idempotent design).

## Scenario 4: Provider Outage (`provider_outage`)
- **Rationale:** LLM providers experience frequent degradation.
- **Expected Impact:** Circuit breaker opens and traffic shifts to fallback provider.
- **Rollback:** Remove `chaos:provider_disabled:<name>:<run_id>` from Redis.

## Scenario 5: WebSocket Desync (`websocket_desync`)
- **Rationale:** Network partitions can drop WebSocket events.
- **Expected Impact:** Client resync mechanism triggers.
- **Rollback:** None needed (self-healing).

## Scenario 6: Stuck Reservations (`stuck_reservations`)
- **Rationale:** Token reservations must expire to free up quota.
- **Expected Impact:** Cleanup job cancels expired reservations.
- **Rollback:** Delete injected reservation rows manually.

## Scenario 7: Queue Corruption (`queue_corruption`)
- **Rationale:** Malformed events shouldn't crash workers.
- **Expected Impact:** Event moves to Dead Letter Queue (DLQ).
- **Rollback:** Clear DLQ manually if needed.

## Scenario 8: Regional Isolation (`regional_isolation`)
- **Rationale:** Total region loss should failover automatically.
- **Expected Impact:** Traffic routes to active regions.
- **Rollback:** Remove `region:isolated:<region>:<run_id>` from Redis.

## Scenario 9: Cache Poisoning (`cache_poisoning`)
- **Rationale:** Bad cache entries can cause cascading failures.
- **Expected Impact:** Schema validation rejects bad cache entries.
- **Rollback:** Delete the poisoned key `semantic_cache:chaos:<run_id>`.

## Scenario 10: Control Plane Outage (`cp_outage`)
- **Rationale:** Control plane orchestrates rules and limits; data plane must survive without it.
- **Expected Impact:** Heartbeat watchdog fires, NOC dashboard updates, routing uses stale rules.
- **Rollback:** Delete `chaos:cp_outage` key.

## Scenario 11: Token Bucket Exhaustion (`token_bucket_exhaust`)
- **Rationale:** Ensure strict rate limiting works accurately under load.
- **Expected Impact:** Specific tenant correctly receives 429 errors.
- **Rollback:** Delete `rate_limit:tenant_chaos` key.

## Scenario 12: SOC Rule Saturation (`soc_saturation`)
- **Rationale:** High volume of security events shouldn't slow down the main event loop.
- **Expected Impact:** SOC pipeline queues events without lagging API responses.
- **Rollback:** Flush `soc:events` stream if memory pressure is high.

## Scenario 13: DR Failover Trigger (`dr_failover_trigger`)
- **Rationale:** Validate DR failover signaling works correctly.
- **Expected Impact:** Global state shifts to failover mode.
- **Rollback:** Delete `dr:failover:active` key.

## Scenario 14: OTel Collector Drop (`otel_drop`)
- **Rationale:** Observability infrastructure failure shouldn't affect the app.
- **Expected Impact:** Telemetry exporter fails silently; app continues normally.
- **Rollback:** Restore `OTEL_EXPORTER_OTLP_ENDPOINT` environment variable.

## Scenario 15: Database Connection Pool Exhaustion (`db_pool_exhaust`)
- **Rationale:** Sudden connection spikes must be handled gracefully.
- **Expected Impact:** API returns 503 or 206 degraded, preventing full crash.
- **Rollback:** Delete `chaos:db_pool_full` key.

## Scenario 16: Semantic Cache Eviction Storm (`cache_eviction_storm`)
- **Rationale:** Ensure massive cache misses don't overwhelm backend providers instantly.
- **Expected Impact:** Cache miss rate spikes; circuit breakers handle the surge gracefully.
- **Rollback:** None needed (cache rebuilds organically).
