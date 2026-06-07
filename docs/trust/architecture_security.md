# Architecture & Security Boundaries

This document provides technical transparency into the Orchestrator's internal architecture, emphasizing network boundaries, tenant isolation, and failure domains.

## High-Level Data Flow

```mermaid
graph TD
    Client[Enterprise Client] -->|TLS 1.3| WAF[Web Application Firewall]
    WAF --> API[FastAPI Orchestration Gateway]
    
    subgraph VPC - Secure Processing Zone
        API -->|1. Authenticate| AuthDB[(Auth & Policy DB)]
        API -->|2. Evaluate EQS| Router[Intelligent Router]
        Router -->|3. Check Budget| Redis[(Redis Budget / State)]
        Router -->|4. Mask PII| Scrubber[PII Scrubbing Engine]
        Scrubber -->|5. Fire & Forget| TelemetryMQ[Redis Telemetry Stream]
    end
    
    Router -->|TLS 1.3| OpenAI[OpenAI API]
    Router -->|TLS 1.3| Anthropic[Anthropic API]
    
    subgraph VPC - Async Observability Zone
        TelemetryMQ --> ArqWorker[Async Telemetry Worker]
        ArqWorker --> PgVector[(PgVector Knowledge Graph)]
        ArqWorker --> AnalyticsDB[(Usage Analytics DB)]
    end
```

## Security Design Principles

### 1. Synchronous vs. Asynchronous Boundaries
- **Synchronous Path (Critical Path):** The API Gateway, Router, and Redis Budget Check. This path is optimized for sub-millisecond overhead. It holds data only in volatile memory.
- **Asynchronous Path (Observability):** The PII Scrubber and Telemetry Stream. This is decoupled from the critical path. If the database fails, the API continues to route traffic successfully (fail-open telemetry).

### 2. Tenant Isolation Middleware
All requests pass through the `tenant_isolation.py` middleware before hitting application logic. 
- `tenant_id` is cryptographically extracted from the JWT/API Key.
- It is injected into the request context (`request.state.tenant_id`).
- All subsequent database queries and Redis keys are automatically prefixed/filtered by this state, preventing cross-tenant data leakage at the framework level.

### 3. Graceful Degradation (Kill Switches)
The platform is equipped with global and tenant-level kill switches. In the event of a severe infrastructure anomaly, operators can disable specific modules (e.g., semantic caching, async telemetry) without taking the core routing engine offline.
