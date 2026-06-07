# Runtime Topology Intelligence

## Actual Deployment Architecture

```mermaid
graph TD
    CF[Cloudflare WAF / CDN] -->|HTTPS| API_GW[Ingress NGINX / API Gateway]
    API_GW -->|Load Balancing| API_PODS[FastAPI Inference Pods]
    
    API_PODS -->|JWT validation, RLS| DB[(PostgreSQL Primary)]
    API_PODS -->|Cache Lookup, Rate Limits| REDIS_CACHE[(Redis Cluster - Hot)]
    API_PODS -->|Semantic Search| VECTOR_DB[(Vector DB / Local SQLite)]
    
    API_PODS -->|LLM Inference (Streaming)| PROVIDERS[OpenAI / Anthropic / Groq]
    
    API_PODS -->|Async Ledger/Telemetry Emit| REDIS_STREAM[(Redis Stream)]
    REDIS_STREAM -->|Consumer Group| WORKER_PODS[Ledger Sync Workers]
    WORKER_PODS -->|Batch Upsert| DB
    WORKER_PODS -->|Telemetry Sink| CLICKHOUSE[(ClickHouse Analytics)]
    
    API_PODS -->|Pub/Sub EVT_ROI_UPDATED| WS_PODS[WebSocket Notification Pods]
    WS_PODS -->|wss://| CLIENTS[React Dashboard / Extension]
```

## Service Characteristics

### FastAPI Inference Pods (Core Routing Layer)
- **Stateful vs Stateless**: 100% Stateless. Session data is never kept in memory.
- **Horizontal Autoscaling**: HPA triggers on CPU > 60%. Extremely horizontally scalable.
- **Vertical Constraints**: Minimal memory footprint, high network I/O.
- **Hot-path Status**: CRITICAL. Sits directly in the inference request path.
- **Latency Sensitivity**: High. Any blocking sync call (e.g., synchronous DB query) creates starvation.
- **Failure Domain**: K8s node failure / Pod eviction.
- **Recovery**: Instantaneous upon rescheduling.
- **Network Dependencies**: Redis, Postgres, External LLM Providers.
- **Cost Scaling Behavior**: Linear with RPS (pod count).

### Ledger Sync Workers
- **Stateful vs Stateless**: Stateless workers, stateful stream tracking via Redis Consumer Groups.
- **Hot-path Status**: Offline/Async. Does not affect inference TTFT.
- **Resource Bottleneck**: Postgres write IOPS.
- **CPU vs Memory**: Low CPU, medium memory (batching payloads).