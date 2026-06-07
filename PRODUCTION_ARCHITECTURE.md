# Production Architecture — AI Runtime Governance Platform

## Overview

The AI Runtime Governance Platform is a hyperscale, production-grade autonomous AI orchestration system. It manages distributed LLM workloads across multiple regions with formal governance, real-time telemetry, and self-healing runtime capabilities.

---

## Architecture Topology

```
                    ┌─────────────────────────────────────────────┐
                    │           Internet / API Gateway            │
                    └─────────────────┬───────────────────────────┘
                                      │
                    ┌─────────────────▼───────────────────────────┐
                    │        Istio Ingress Gateway                │
                    │    (mTLS + AuthorizationPolicy)             │
                    └────────────┬────────────────────────────────┘
                                 │ 90/10 canary split
               ┌─────────────────▼─────────────────┐
               │     FastAPI API Pods (stable/canary)│
               │   - 14-layer middleware stack       │
               │   - Zero-trust RBAC                 │
               │   - Bulkhead + circuit breakers      │
               │   - OTel auto-instrumentation        │
               └──────┬────────────────┬────────────┘
                      │                │
         ┌────────────▼───┐  ┌────────▼──────────────┐
         │ Redis Cluster   │  │ PostgreSQL (primary)  │
         │ (cache/lock/   │  │ + logical replication  │
         │  rate-limit)   │  │   to 2 read replicas   │
         └────────────────┘  └───────────────────────┘
                      │
         ┌────────────▼──────────────────────────────┐
         │        NATS JetStream (streaming)          │
         │  - workflow.state                          │
         │  - policy.evaluation                       │
         │  - telemetry.snapshots                     │
         │  - workflow.escalation                     │
         └───────────────────────────────────────────┘
                      │
         ┌────────────▼──────────────────────────────┐
         │    OTel Collector DaemonSet                │
         │   Traces → Tempo | Metrics → Prometheus    │
         │   Logs → Loki                              │
         └───────────────────────────────────────────┘
```

---

## Key Components

### 1. Autonomous Orchestration Engine (`autonomous_orchestration/`)
- **DAGEngine**: Topological sort of workflow execution graphs
- **AsyncDAGExecutor**: Parallel batch execution via `asyncio.gather`
- **AgentRegistry**: Dynamic task registration with validation
- **StateCheckpointer**: WAL-based crash-safe state persistence
- **SupervisionTree**: Per-node retry budget + human escalation trigger
- **WALWriter/WALReader**: Deterministic replay for cross-region recovery
- **ReplayCoordinator**: Hash-validated deterministic replay

### 2. Policy Engine (`policy_engine/`)
- **PolicyParser**: Full Lark-based DSL parser with grammar validation
- **PolicyCompiler**: AST → EvalStep IR with constant folding + short-circuit
- **PolicyEvaluator**: O(conditions) evaluation with 11 operator types
- **PolicyAuditLogger**: Redis Streams audit trail (last 100k events/policy)

### 3. Streaming Fabric (`services/streaming/`)
- **NATSClient**: JetStream durable subscriptions with fallback
- **TelemetryPublisher**: Real psutil + Prometheus metrics, published every 2s
- **EventSchemas**: Typed Pydantic events for all streaming subjects

### 4. Distributed Coordination (`services/coordination/`)
- **LeaderElection**: Redis SET NX PX with Lua CAS renewal
- **StateSync**: Cross-region KV with TTL (backed by Redis, NATS JV ready)

### 5. Observability Stack
- **OTel Collector** (DaemonSet): Receives OTLP → routes to Tempo/Prometheus/Loki
- **Prometheus**: Scrapes `/metrics` every 15s
- **Grafana Tempo**: Distributed tracing with P99 latency
- **Grafana Loki**: Structured log aggregation
- **Grafana Dashboards**: Pre-built for SLO tracking

### 6. Service Mesh (`k8s/istio/`)
- **VirtualService**: Canary split (90/10), fault injection headers
- **DestinationRule**: LEAST_CONN + mTLS + outlier detection (auto-eject after 5 consecutive errors)
- **PeerAuthentication**: Strict mTLS across entire `universal-ai` namespace

---

## Environment Variables

| Variable | Default | Purpose |
|----------|---------|---------|
| `SERVICE_NAME` | `ai-runtime-governance` | OTel service name |
| `SERVICE_VERSION` | `2.0.0` | OTel service version |
| `OTEL_COLLECTOR_ENDPOINT` | `http://localhost:4317` | OTel Collector gRPC endpoint |
| `OTEL_TRACES_SAMPLE_RATE` | `0.1` | Baseline trace sampling rate (10%) |
| `REDIS_URL` | `redis://localhost:6379/0` | Primary Redis connection |
| `NATS_URL` | `nats://localhost:4222` | NATS JetStream endpoint |
| `WAL_DIR` | `/tmp/execution_wal` | Autonomous execution WAL path |
| `CHECKPOINT_DIR` | `/tmp/autonomous_wal` | State checkpoint WAL path |
| `CHAOS_ENABLED` | `false` | Enable chaos injection endpoints |
| `CHAOS_TOKEN` | _(empty)_ | Secret token for chaos endpoints |
| `ENV` | `development` | Runtime environment |
| `REGION` | `local` | Deployment region |
| `ESCALATION_WEBHOOK_URL` | _(empty)_ | Human escalation webhook |

---

## Deployment Checklist

- [ ] OTel Collector DaemonSet deployed (`k8s/observability/otel-collector-deployment.yaml`)
- [ ] Istio sidecar injection enabled on `universal-ai` namespace
- [ ] Istio VirtualService, DestinationRule, PeerAuthentication applied
- [ ] Redis Sentinel (3 nodes) configured with `REDIS_URL`
- [ ] NATS JetStream cluster (3 nodes) configured with `NATS_URL`
- [ ] Prometheus remote-write to OTel Collector enabled
- [ ] Grafana Tempo datasource connected
- [ ] `ENV=production` set on all production pods
- [ ] `CHAOS_ENABLED=false` (default) verified on all production pods
