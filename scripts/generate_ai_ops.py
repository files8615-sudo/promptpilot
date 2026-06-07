import os
import textwrap

AI_DIR = os.path.join(os.getcwd(), ".ai")
os.makedirs(AI_DIR, exist_ok=True)

FILES = {}

# PHASE 1 — RUNTIME TOPOLOGY INTELLIGENCE
FILES["RUNTIME_TOPOLOGY.md"] = """# Runtime Topology Intelligence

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
"""

# PHASE 2 — DISTRIBUTED FAILURE SCENARIOS
FILES["FAILURE_SCENARIOS.md"] = """# Distributed Failure Scenarios & Propagation

## 1. Provider Brownouts (Elevated Latency/Errors)
- **Trigger**: Anthropic or OpenAI API experiences degraded performance (5xx errors, high TTFT).
- **Blast Radius**: Increased inference latency for assigned requests.
- **Detection**: `observability.py` detects P95 latency > `LATENCY_SLO_MS` and consecutive 502/504 errors.
- **Auto-recovery**: `FallbackChainBuilder` immediately routes next requests and retries current request to `Fallback Level 1` (e.g., Groq Llama 3).
- **Cost Impact**: Temporary drift in unit economics (fallback might be cheaper or more expensive).

## 2. Redis Stream Partition / Lag Explosion
- **Trigger**: Ledger workers die or network partition drops Redis stream consumption.
- **Blast Radius**: Billing ledger falls out of sync. `WalletGuard` evaluates stale daily spend.
- **Data Consistency Risks**: HIGH. Users might exceed daily budget `per_day_usd` because the sync hasn't updated Postgres.
- **Mitigation**: Alerting on Redis Consumer Group Lag > 10,000. Fallback: FastAPI pods can dynamically switch to synchronous DB billing writes if Redis ping fails, though this massively degrades inference latency.

## 3. WebSocket Fanout Overload
- **Trigger**: 100k+ concurrent active dashboard users triggering `EVT_ROI_UPDATED` simultaneously.
- **Blast Radius**: WebSocket pods OOM or saturate connection limits.
- **Containment**: WebSocket pods are strictly isolated from Inference pods. Inference remains unaffected.
- **Auto-recovery**: K8s evicts WS pods, clients implement exponential backoff reconnection.

## 4. Cache Stampede / Thundering Herd
- **Trigger**: Global hot prompt (e.g., a viral benchmark payload) requested 10k times a second before the first request writes to cache.
- **Blast Radius**: Massively duplicate calls to LLM provider.
- **Mitigation**: Request coalescing / Promise-based locking in the Edge layer.
"""

# PHASE 3 — CONTEXT ENGINEERING INTELLIGENCE
FILES["CONTEXT_ENGINEERING.md"] = """# Context Engineering & Layered Memory

## Architecture of Context Compression
The system relies on an aggressive Layered Memory architecture initiated by the VS Code Extension (`SupervisorAgent`).

### 1. AST Pruning
- **Why it exists**: Sending whole files to LLMs wastes tokens on imports and boilerplate.
- **Execution**: Extension extracts only the relevant function definitions and class signatures via Abstract Syntax Trees.
- **Token Impact**: Reduces raw payload size by 40-70%.

### 2. Semantic Chunk Ranking
- **Why it exists**: To prioritize context within the `max_context_tokens` ceiling.
- **Logic**: TF-IDF and dense embedding similarity against the user's prompt. 
- **Attention Prioritization**: Highest scoring chunks are placed at the END of the context window (Recency Bias optimization for LLM attention heads).

### 3. Agent Memory Layering
- **Short-term Memory**: The current conversational turn.
- **Episodic Memory**: Summaries of past turns.
- **Semantic Memory**: Persistent embeddings of the user's codebase.
- **Deduplication**: SHA-256 hashes of context chunks prevent sending duplicate file contents in the same session.

### Quality Tradeoffs
- **Hallucination Risk**: High if AST pruning removes critical implicit dependencies (e.g., a global configuration object used inside a pruned function).
"""

# PHASE 4 — CACHE INVALIDATION INTELLIGENCE
FILES["CACHE_INVALIDATION.md"] = """# Cache Invalidation Strategy

## Hierarchy
1. **L1 Cache (Exact Prompt Match)**: Redis key-value. 
2. **L2 Cache (Semantic Match)**: Vector DB search (threshold > 0.95 cosine similarity).

## Invalidation Strategies

### Tenant-Scoped Invalidation
- **Trigger**: User deletes a repository or revokes access.
- **Mechanism**: All cache keys are strictly prefixed with `tenant_id:`. A background worker executes a `SCAN` and `DEL` for L1, and a batch delete by metadata in L2.

### Semantic Drift Protection
- **Trigger**: The codebase changes.
- **Execution**: The VS Code extension emits a `REPO_MODIFIED` webhook.
- **Action**: Invalidate all L2 embeddings associated with the specific file paths modified.

### Cache Poisoning Protection
- **Attack Vector**: User injects malicious context to permanently cache a bad response.
- **Mitigation**: 
  - Cache writes are strictly tenant-isolated. Tenant A cannot poison Tenant B.
  - TTL (Time To Live) is strictly enforced (e.g., 7 days) to ensure natural decay of potentially degraded answers.
"""

# PHASE 5 — MULTI-TENANT ISOLATION INTELLIGENCE
FILES["MULTI_TENANT_ISOLATION.md"] = """# Multi-Tenant Enterprise Isolation

## Trust Boundaries
1. **API Perimeter**: JWT validation validates `tenant_id` claims.
2. **Database Layer (Postgres)**: Row-Level Security (RLS) policies enforce `tenant_id = current_setting('app.current_tenant')`.
3. **Cache Layer**: Redis namespaces `prefix:tenant_id:*`.

## Isolation Guarantees
- **Data Leakage**: Mathematically impossible via SQL injection due to RLS.
- **Token Bleed**: Telemetry and billing streams inject `tenant_id` at the edge gateway. 

## Shared Infra Risks
- **Noisy Neighbor**: Tenant A launching 100k agent loops saturates the FastAPI pods.
- **Mitigation**: Token bucket rate limiting applied *per tenant* at the NGINX/Gateway ingress before hitting FastAPI pods.
"""

# PHASE 6 — QUEUE TOPOLOGY INTELLIGENCE
FILES["QUEUE_TOPOLOGY.md"] = """# Queue & Async Topology

## Redis Streams Topology
- **Stream**: `telemetry_stream`
- **Consumer Group**: `ledger_workers`
- **Semantics**: At-least-once delivery.
- **Deduplication**: PostgreSQL `request_id` acts as the idempotency key during `INSERT ON CONFLICT DO NOTHING`.

## Dead Letter Queues (DLQ)
- **Trigger**: Worker fails to process a payload 3 times (e.g., schema mismatch).
- **Action**: Message moved to `telemetry_dlq`.
- **Manual Recovery**: SRE inspects DLQ, modifies schema, and replays via administrative script.

## Backpressure Handling
- If `XPENDING` count grows beyond threshold, horizontal pod autoscaler (HPA) spins up more worker pods to increase consumption rate.
- If Redis memory reaches 90%, stream maxlen trims oldest records (Data loss risk, but prevents infra crash).
"""

# PHASE 7 — STREAMING INFRASTRUCTURE INTELLIGENCE
FILES["STREAMING_ARCHITECTURE.md"] = """# Streaming Architecture

## SSE Lifecycle (Server-Sent Events)
1. Request hits FastAPI. `engine.decide` selects provider.
2. `ProviderAdapter.stream_generator` yields chunks.
3. FastAPI returns `StreamingResponse`.
4. Disconnect Handling: `asyncio.CancelledError` caught.

## Cost & Token Streaming
- We cannot wait for the final payload to calculate tokens because users frequently cancel generation early.
- **Stream Normalization**: All provider adapters must yield a standardized `(chunk_text, chunk_tokens, is_final)` tuple.
- **Cancellation Propagation**: If the client drops the TCP connection, FastAPI catches the disconnect, sends a cancellation signal to the `ProviderAdapter`, which closes the upstream HTTP connection to Anthropic/OpenAI immediately, preventing further token burn.
"""

# PHASE 8 — THREAT MODELING INTELLIGENCE
FILES["THREAT_MODEL.md"] = """# Threat Modeling & Security Enclaves

## 1. Provider Key Leakage (BYOK Vector)
- **Attack Vector**: Database read exposure or memory dump.
- **Mitigation**: BYOK keys are encrypted at rest using AES-256-GCM. The encryption key is stored in Azure Key Vault / AWS KMS, never in the database.
- **Blast Radius**: Single tenant key compromise.

## 2. Agent Jailbreaks (Loop Exploitation)
- **Attack Vector**: Prompt injection causing the autonomous agent to trigger endless tool calls, burning the tenant's daily budget instantly.
- **Mitigation**: Hard constraint `max_agent_steps` in `PlanQuotas`. Circuit breaker throws exception after limit is hit, regardless of agent intent.

## 3. Webhook Spoofing (Billing Fraud)
- **Attack Vector**: Attacker sends fake Stripe `payment_intent.succeeded` payloads to artificially upgrade to PRO_PLUS.
- **Mitigation**: Stripe Signature validation using cryptographic webhook secrets in `auth.py`/`dependencies.py`.
"""

# PHASE 9 — AI AGENT MUTATION POLICY
FILES["AI_MUTATION_POLICY.md"] = """# AI Agent Mutation Policy

**FOR AUTONOMOUS AGENTS (Claude Code, Cursor, Copilot)**

## Directory Classifications

### 🔴 HIGH RISK (Requires Human Approval)
- `services/plan_config.py` - Modifying limits impacts revenue.
- `auth.py` & `dependencies.py` - Modifying JWT or tenant injection risks massive data breaches.
- `database/models.py` - Modifying core schema can cause irreversible data corruption.
- `services/routing/engine.py` - Core execution logic.

### 🟡 CAUTION (Test Driven Edits Only)
- `providers/*_adapter.py` - Modifying LLM integration. MUST run e2e tests simulating upstream failure.
- `frontend/src/components/PricingView.jsx` - Monetization UI.

### 🟢 SAFE (Autonomous Editing Permitted)
- `docs/*`
- `tests/*` (Unless relaxing existing assertions)
- `frontend/src/` (Non-billing components)

## Rollback Triggers
- Any automated deploy that spikes 500 errors > 1% over a 5-minute window automatically rolls back the K8s deployment.
"""

# PHASE 10 — ROUTING ECONOMICS SIMULATION
FILES["ROUTING_ECONOMICS_SIMULATION.md"] = """# Routing Economics Simulation

## Provider Arbitrage Strategy
The engine dynamically arbitrages intelligence vs cost. 

- **Scenario**: A PRO user submits a 20k token codebase query. 
- **Cost on Claude 3.5 Sonnet**: ~$0.06 (input). 
- **Margin Check**: If `daily_spend` + $0.06 drops profit margin below `MARGIN_FLOOR_PCT` (40%), the Economics Router evaluates semantic complexity.
- **Arbitrage**: If `ComplexityScore` < 0.40, router forces downgrade to Groq Llama 3 70B (Cost: ~$0.01).
- **Result**: Margin preserved. User receives acceptable answer for low-complexity task.

## BYOK Impact Simulation
- In a pure proxy model, heavy users (P99) cost the platform $50+/month, destroying the $20/month subscription economics.
- With BYOK, variable COGS drops to near zero. 
- **New Economics**: The platform pays only for Redis/Postgres I/O and FastAPI compute. Gross margins on PRO_PLUS subscriptions scale asymptotically to 95%.

## Semantic Cache ROI
- **Simulation**: 100,000 requests/day. 
- **L1 Hit Rate**: 15%. **L2 Hit Rate**: 10%.
- **Savings**: 25% reduction in API calls. 
- **Value Prop**: Enterprise clients save exactly 25% of their LLM API bill by using our Inference OS, easily justifying the SaaS subscription fee.
"""

def generate_docs():
    for filename, content in FILES.items():
        filepath = os.path.join(AI_DIR, filename)
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(content.strip())

    print(f"Successfully generated {len(FILES)} advanced distributed systems intelligence files in {AI_DIR}.")

if __name__ == "__main__":
    generate_docs()
