# 🚨 AI SaaS Enterprise Incident Runbook

This runbook outlines standard operating procedures (SOP), deterministic failover logic, and RCA steps for critical system scenarios.

## 1. Redis Outage
**Context**: Redis acts as the L1/L2 cache, rate limiter, and async queue (Redis Streams). 
**Impact**: Cache misses spike, rate limiting fails open (or closed), async billing events queue in-memory on workers.
**Detection**: `RedisDown` alert, `QueueDurabilityLag` spike.
**Automated Recovery**:
- Services dynamically switch to `LocalMemoryCache` fallback (graceful degradation).
- Worker queues buffer billing events in PostgreSQL WAL or local disk buffer until Redis returns.
**Manual SOP**:
1. Check Sentinel/Cluster status: `kubectl exec -it redis-0 -- redis-cli cluster info`
2. If cluster partition, trigger manual failover: `scripts/sre_recovery.py --action force-redis-failover`

## 2. PostgreSQL Failover
**Context**: The absolute source of truth for Financial, Energy, and Usage ledgers.
**Impact**: Temporary write-blocking. 
**Detection**: `PgBouncerErrors` or Patroni `LeaderElection` alerts.
**Automated Recovery**:
- Patroni automates leader election within 10-15s.
- PgBouncer pauses queries (`PAUSE`) instead of dropping them during failover.
- API requests block temporarily and succeed once the new leader is promoted.
**Manual SOP**:
1. Check Patroni state: `kubectl exec -it postgres-0 -- patronictl list`
2. If split-brain occurs, forcefully reinitialize replica: `patronictl reinit <cluster> <node>`

## 3. Provider Outage (e.g., OpenAI API down)
**Context**: Primary inference provider returning 5xx or timing out.
**Impact**: Inference requests fail.
**Detection**: `ProviderFailoverStorm` alert, High `ProviderLatency`.
**Automated Recovery**:
- `RoutingEconomicsEngine` automatically shifts weights away from the degraded provider.
- In-flight requests fallback transparently to Anthropic/Groq.
**Manual SOP**:
1. Hard-disable the provider to prevent retry storms: `scripts/sre_recovery.py --action disable-provider --provider openai`

## 4. Webhook Replay Flood (e.g., Stripe/Razorpay)
**Context**: Malicious actor or broken gateway sending millions of duplicate webhook events.
**Impact**: High database load.
**Detection**: High throughput on `/webhooks/*`, OPA rate limit violations.
**Automated Recovery**:
- OPA and Istio rate limiting throttle ingress requests.
- Idempotency middleware rejects duplicate `stripe_event_id` or `razorpay_signature` instantly via Redis check.
**Manual SOP**:
1. Ensure WAF rate limits are active.
2. Verify Idempotency success rate in Grafana.

## 5. WebSocket Desync & Stuck Reservations
**Context**: Clients disconnect unexpectedly, leaving Energy Wallet funds in a "Reserved" state, locking user balances.
**Impact**: Users cannot generate new requests due to artificial insufficient funds.
**Detection**: `StuckReservationsAccumulating` alert.
**Automated Recovery**:
- Sweeper CronJob (`ledger-reconciliation`) identifies reservations older than 5 minutes with no active WS connection and rolls them back.
**Manual SOP**:
1. Trigger manual sweep: `scripts/sre_recovery.py --action clear-stuck-reservations`

## 6. Region Isolation
**Context**: Entire region (e.g., `us-east-1`) loses connectivity.
**Impact**: Global traffic drops by 50%.
**Detection**: BGP route drops, `MultiRegionIsolation` alerts.
**Automated Recovery**:
- Route53 / Global Accelerator automatically routes traffic to `eu-west-1`.
- Active-Active Postgres replication promotes `eu-west-1` local DB to primary if global primary is lost.
**Manual SOP**:
1. Verify Route53 health checks.
2. Confirm cross-region asynchronous queue (if applicable) is draining safely.

## 7. Cache Poisoning
**Context**: Malicious injection of bad semantic cache responses.
**Impact**: Users receive incorrect or dangerous AI responses from cache.
**Detection**: High rate of user downvotes/reports on cached responses.
**Automated Recovery**:
- L4 Context / Semantic Cache automatically evicts keys with low confidence thresholds.
**Manual SOP**:
1. Instantly invalidate semantic cache: `scripts/sre_recovery.py --action flush-semantic-cache`
2. Rollback deployment if poisoning originated from a bad model routing prompt.
