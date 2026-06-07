# Runtime Topology

This document defines the enterprise runtime shape for the platform after the
monolith refactor.

## Service Ownership

| Service | Responsibility | Async boundary | Queue lanes |
| --- | --- | --- | --- |
| `auth-service` | JWT/JWKS validation, sessions, identity bootstrap | Synchronous edge auth only | `auth-events` |
| `governance-service` | Admission control, policy, compliance, audit trails | Decisions sync, writes async | `audit-ledger`, `policy-events` |
| `billing-service` | Plans, wallet, invoices, settlements, cost controls | Admission sync, settlement async | `billing-ledger`, `billing-outbox` |
| `analytics-service` | Read models, rollups, metrics, cached dashboards | Cache-first async recompute | `analytics-read-model`, `metrics-rollups` |
| `inference-router` | Model routing, provider selection, quota and backpressure | Routing sync, execution queued/streamed | `inference-fast`, `inference-heavy`, `provider-admission` |
| `websocket-gateway` | Realtime fan-out and socket auth | Stateless gateway | `ws-fanout`, `pubsub-events` |

## New Service Topology

```mermaid
flowchart LR
    Client[Web / API Clients] --> GW[Edge Gateway]
    GW --> AUTH[auth-service]
    GW --> GOV[governance-service]
    GW --> BILL[billing-service]
    GW --> ANA[analytics-service]
    GW --> INF[inference-router]
    GW --> WS[websocket-gateway]

    AUTH --> ID[(Identity Store)]
    GOV --> AUD[(Audit Log)]
    BILL --> LED[(Billing Ledger)]
    ANA --> CACHE[(Read Cache)]
    INF --> Q[(Work Queues)]
    WS --> BUS[(Event Bus)]
```

## Dependency Graph

```mermaid
graph TD
    api[FastAPI edge API] --> auth[auth-service]
    api --> gov[governance-service]
    api --> bill[billing-service]
    api --> analytics[analytics-service]
    api --> router[inference-router]
    api --> ws[websocket-gateway]

    router --> queues[(isolated queue lanes)]
    analytics --> redis[(read cache)]
    bill --> db[(PostgreSQL)]
    gov --> audit[(append-only audit store)]
```

## Execution Lifecycle

```mermaid
sequenceDiagram
    participant C as Client
    participant G as Edge Gateway
    participant A as Auth
    participant P as Policy/Governance
    participant B as Billing
    participant R as Inference Router
    participant Q as Async Work Queue

    C->>G: request
    G->>A: validate token / session
    A-->>G: principal
    G->>P: admission / policy check
    P-->>G: allowed / denied
    G->>B: budget / entitlement check
    B-->>G: approved / rejected
    G->>R: route or enqueue execution
    R->>Q: isolate workload by lane
    Q-->>R: result / event
    R-->>G: response or stream
    G-->>C: final response
```

## Async Boundary Map

- Sync boundaries: authentication, policy admission, budget admission, route selection.
- Async boundaries: cost ledger writes, audit writes, analytics recompute, job execution, websocket fan-out, reconciliation loops.
- Hard rule: no background worker may block the request event loop; all long-running work must move to a queue lane or a separate service.

## Migration Plan

1. Extract the edge responsibilities into dedicated deployments while preserving the current monolith as a compatibility gateway.
2. Dual-write audit, billing, and analytics events into the new lanes.
3. Cut over read paths for analytics and billing plans first, then move inference routing, then websocket fan-out.
4. Retire monolithic startup workers after the last lane is serving from its dedicated deployment.

## Rollback Strategy

- Keep the monolith gateway live until every dedicated service passes readiness and smoke checks.
- Route traffic back through the gateway by flipping ingress/service selectors, not by redeploying the application image.
- Maintain dual-write until the rollback window closes.
- Preserve old queue consumers for one full retention cycle so in-flight jobs can drain safely.

## Autoscaling Readiness

- Gateway and inference routing scale on CPU, latency, and queue depth.
- Websocket gateway scales on connection count and fan-out backlog.
- Analytics scales on read QPS and cache miss rate.
- Billing and governance scale more conservatively because consistency is prioritized over raw throughput.

## Performance Impact

- Removes startup-side background contention from the request loop.
- Isolates noisy queue workloads so inference latency is not coupled to billing reconciliation.
- Reduces p99 tail latency by keeping policy, budget, and routing decisions synchronous but short.
- Improves horizontal scaling because each service has a single workload profile and a single autoscaling strategy.
