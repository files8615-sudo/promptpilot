# Control Plane Architecture & Operational Lifecycle

This document defines the systemic boundaries, initialization sequences, and failure isolation domains for the distributed AI Orchestration Control Plane. It serves as the source of truth for platform operators.

## 1. Subsystem Boundaries & Lifecycle Ownership

The platform is divided into three primary control planes:
1. **Core Routing Engine (Stateless)**: Evaluates EQS, selects providers, proxies traffic. 
   - *Owner*: `services/routing/`
2. **Telemetry & Insight Warehouse (Stateful, Async)**: Ingests traffic asynchronously, extracts ML features, generates dashboards.
   - *Owner*: `services/telemetry/`
3. **Billing & Economics Gate (Stateful, Critical Path)**: Enforces sub-2ms budget caps and forecasts spend.
   - *Owner*: `services/billing/`

## 2. Startup Sequencing & Critical Paths

The control plane MUST initialize in the following strict order to prevent race conditions during cold starts:
1. **Infrastructure**: Postgres DB → Redis Cache → Redis PubSub/Streams.
2. **State Hydration**: Load `runtime_config` (validating HMAC signature) → Hydrate `eqs_windows` from Postgres into Redis.
3. **Background Workers**: `TelemetryIngestor` (async queue) → `BillingWorker` (arq).
4. **API Gateway**: Start FastAPI. (If the API starts before background workers, in-memory queues will overflow).

## 3. Failure Isolation Domains

The system is designed to degrade gracefully (Fail Open / Fail Safe depending on domain):
- **Redis Outage**: If Redis fails, the `BillingEnforcement` gate fails *OPEN* (allows traffic, logs warning). The routing engine falls back to Postgres for configurations.
- **Postgres Outage**: If Postgres locks, the `TelemetryIngestor` buffers up to 10,000 events in memory, then drops events to prevent OOM. Routing continues unaffected using Redis cached configs.
- **Provider Outage**: Automatic circuit breaker trips to `OPEN`. Routing shifts to fallback providers. Probes run every 60s.

## 4. Redis Keyspaces Reference

Strict namespace isolation is enforced in Redis:
- `budget:org:{org_id}`: Current spend tracker (Lua INCRBYFLOAT target).
- `failover:prov:{provider_id}`: Circuit breaker state (OPEN/CLOSED/HALF_OPEN).
- `cache:semantic:{hash}`: Routing semantic cache responses.
- `stream:events:internal`: The unified Redis Stream for internal messaging.

## 5. Event Flow & Rollback Flow

**Event Flow**:
API Request -> Routing Event Emitted -> Redis Stream -> (Consumer Group A: Billing Ledger, Consumer Group B: Telemetry Warehouse).

**Rollback Flow**:
Operator triggers rollback -> Snapshot ID retrieved -> Replay Inspector compares snapshot context (flags, hashes) against live context -> If safe, atomic pointer swap in Postgres -> Cache invalidation broadcast via PubSub -> Routing shifts globally.
