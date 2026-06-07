import os
import textwrap

AI_DIR = os.path.join(os.getcwd(), ".ai")
ADR_DIR = os.path.join(AI_DIR, "adr")

os.makedirs(AI_DIR, exist_ok=True)
os.makedirs(ADR_DIR, exist_ok=True)

FILES = {}

# PHASE 1 & 2 & 3: Deep architecture updates
FILES["REAL_DEPENDENCY_GRAPH.md"] = """# Core System Dependency & Execution Graphs

## 1. Routing Subsystem (`services/routing/`)
### Import Graph
`engine.py` -> `provider_registry.py`, `dynamic_weighter.py`, `cost_predictor.py`, `fallback_orchestrator.py`
`cost_predictor.py` -> `services/plan_config.py`, `database/models.py`
`fallback_orchestrator.py` -> `providers/*_adapter.py`

### Execution Order & Call Graph
1. `FastAPI.api_route` -> `engine.decide(RoutingRequest)`
2. `engine.decide` checks `CacheRouter` -> Returns L1 Hit OR proceeds.
3. `engine.decide` -> `ComplexityClassifier.classify()`
4. `engine.decide` -> `ModelConstraints` check.
5. `engine.decide` -> `DynamicWeighter.select_provider(tier)`
6. `engine.decide` -> `CostPredictor.estimate(provider, model)`
7. `engine.decide` -> `CostPredictor.compute_margin()`
8. `engine.decide` -> `FallbackChainBuilder.build(tier)`
9. Returns `RoutingDecisionV2` -> Emits telemetry -> Executes `fallback_orchestrator.execute()`.

### Middleware Chain
`Request` -> `RateLimitMiddleware` -> `JWTAuthMiddleware` -> `TenantQuotaMiddleware` -> `PIIScrubberMiddleware` -> `RoutingEngine`

### Async Boundaries
- Synchronous: Decision logic (`engine.decide`), Config parsing, Cache matching (if local).
- Asynchronous: External LLM Provider calls, Redis Stream publishing, DB Ledger writes.

### Failure Propagation Paths
- **DB Ledger Failure**: Queues locally in memory, async flushes via `sync_worker`. Does NOT block inference.
- **Provider API Timeout**: Caught by `fallback_orchestrator`, triggers `execute_next_in_chain()`. Blast radius contained.
- **Redis Cache Failure**: Bypasses semantic cache (degrades to L0 direct generation). Blast radius: Increased inference latency and COGS.
"""

# PHASE 4: Billing + Economics Execution Intelligence
FILES["BILLING_EXECUTION_FLOW.md"] = """# Billing & Ledger Execution Flow

## 1. Subscription State Machine
- `TRIAL`: 14 days, hard limits via `COST_CEILINGS.per_day_usd`.
- `ACTIVE_PRO`: Paid via Stripe. Soft limits, downgrade pathways active.
- `ACTIVE_PRO_PLUS`: Enterprise scale. Custom rate limits. BYOK enabled.
- `PAST_DUE`: Failed payment. Grace period of 3 days before degrading to `FREE` constraints.
- `CANCELED`: Immediate transition to `FREE` upon billing cycle end.

## 2. Quota Enforcement Flow
1. **Pre-Inference (`dependencies.py`)**: `WalletGuard` checks `Redis` for `tenant_id:daily_spend`.
2. **Evaluation**: If `daily_spend` > `CostCeilings.per_day_usd`, check `DowngradePolicy`.
3. **Action**: If policy is `block`, HTTP 429 returned. If `downgrade_model`, `req.force_tier` is mutated to `cheap`.
4. **Post-Inference**: Final `actual_cost_usd` published to `EVT_LEDGER_UPDATE`.

## 3. Cost Predictor Lifecycle
- Triggered dynamically inside `engine.decide`.
- Reads `TokenEstimator.estimate(raw_input)`.
- Multiplies by `ProviderPricing.per_1m_input`.
- Predicts output tokens using `HistoricalAverage(task_type)`.
- Fails safe: If provider pricing missing, falls back to `default_tier_pricing`.

## 4. Ledger Synchronization
- **Producer**: FastAPI request context upon completion.
- **Queue**: Redis Stream `billing_ledger_events`.
- **Consumer**: `workers/ledger_sync.py` consumes in batches of 100.
- **Persistence**: Writes atomic Upserts to Postgres `tenant_billing_ledger`.
- **Idempotency**: Managed via `request_id` unique constraint.

## 5. Margin Protection Systems
- Enforced at routing layer (Rule 11).
- `compute_margin(cost_usd, monthly_revenue, monthly_spend)`
- If projected margin drops below `MARGIN_FLOOR_PCT` (e.g., 40%), forces downgrade from `high` tier to `mid` tier to preserve unit economics.
"""

FILES["TOKEN_ECONOMICS.md"] = """# Token Economics & Cost Architecture

## Business Logic
The system monetizes via the "Efficiency Tax" and BYOK (Bring Your Own Key).
We do not mark up tokens; we mark up the *intelligence layer* (caching, routing, compression).

## Abuse Prevention
- **Prompt Stuffing**: Mitigated by `max_context_tokens`. Hard cap at 32k for PRO_PLUS.
- **Loop Abuse**: Autonomous agents capped at `max_agent_steps` (e.g., 100).
- **Sybil Attacks**: IP-based rate limiting on free tiers before Auth middleware.

## Multi-Tenant Billing Isolation
- Every ledger write is scoped by `tenant_id`.
- Cross-tenant token bleed is architecturally impossible due to strict Row-Level Security (RLS) policies in Postgres.
"""

FILES["MARGIN_PROTECTION.md"] = """# Margin Protection Architecture

## Core Invariants
1. The platform MUST NOT operate at a negative gross margin for any single tenant over a 24-hour period.
2. High-tier models (GPT-4o, Claude 3.5 Sonnet) are mathematically barred for users whose LTV/CAC ratio is unprofitable, unless they are on BYOK.

## Detection Strategy
- `observability.py` emits `margin_alert` when `projected_margin_pct < 0`.
- Datadog triggers PagerDuty if fleet-wide margin drops below 35% for 10 minutes.

## Recovery Strategy
- Automated fallback to `cheap` tier models (e.g., Llama 3 8B via Groq) which operate at near-zero variable cost.
"""

# PHASE 5: CRITICAL INVARIANTS + DO-NOT-BREAK RULES
FILES["INVARIANTS.md"] = """# System Invariants & Do-Not-Break Rules

These invariants represent the physical laws of the Prompt Intelligence platform. AI agents modifying code MUST verify these hold true.

## 1. NEVER bypass middleware auth
- **Why**: Tenant isolation relies on JWT claims injected by middleware.
- **Blast Radius**: Severe. Cross-tenant data leakage. PII exposure.
- **Detection**: E2E tests `test_no_auth.py` will fail. Semgrep rules will flag missing `Depends(get_current_user)`.

## 2. ALL provider calls MUST generate telemetry
- **Why**: Billing and Margin Protection require 100% accurate token accounting.
- **Blast Radius**: Unbilled usage, ruined unit economics.
- **Detection**: Log anomaly detection (Provider requests without corresponding ledger updates).

## 3. ALL routing decisions MUST persist `RoutingDecisionV2`
- **Why**: The "Data Product" relies on auditable routing traces to prove ROI to enterprise clients.
- **Blast Radius**: Dashboard data inconsistencies.
- **Detection**: CI/CD schema validation.

## 4. ALL semantic cache writes MUST include tenant scope
- **Why**: Prevent cross-tenant poisoning where Tenant A sees Tenant B's cached PII.
- **Blast Radius**: Critical security breach. GDPR violation.
- **Recovery**: Purge entire Redis cache cluster and invalidate all tokens.

## 5. Streaming responses MUST support cancellation tokens
- **Why**: Disconnected clients must terminate backend LLM generation to save tokens.
- **Blast Radius**: Runaway LLM generation costs.

## 6. Provider adapters MUST support retries
- **Why**: Third-party LLM APIs are inherently unstable.
- **Blast Radius**: Elevated 502/504 error rates for end users.

## 7. Billing writes MUST be idempotent
- **Why**: Redis Stream workers may process the same batch twice during network partitions.
- **Detection**: `request_id` unique constraint violations in PostgreSQL.

## 8. Webhook handlers MUST tolerate replay attacks
- **Why**: Stripe sends duplicate webhooks.
- **Detection**: `webhook_events` table deduplication via `stripe_event_id`.

## 9. Queue workers MUST support deduplication
- **Why**: At-least-once delivery semantics in Redis Streams.

## 10. Agent loops MUST enforce loop ceilings
- **Why**: Autonomous agents can infinite-loop, draining wallet balances instantly.
- **Recovery**: Circuit breaker throws `AgentLoopExceededException`.
"""

# PHASE 6: MONOREPO OWNERSHIP INTELLIGENCE
FILES["OWNERSHIP_MAP.md"] = """# Monorepo Ownership & Operational Risk

## `services/routing/`
- **Owner**: AI Infrastructure Team
- **Operational Criticality**: TIER 1 (Critical)
- **Deployment Risk**: HIGH. Any bug here breaks inference for all users.
- **AI-Agent Modification Risk**: EXTREME. Do not modify without deep tracing.

## `services/plan_config.py`
- **Owner**: RevOps & Platform Engineering
- **Business Criticality**: TIER 1 (Critical)
- **Deployment Risk**: HIGH. Controls monetization and limits.

## `frontend/`
- **Owner**: UI/UX Team
- **Deployment Risk**: LOW. Stateless React app.
- **Rollback Difficulty**: TRIVIAL. Revert Vercel deployment.

## `extension-vscode/`
- **Owner**: DevTools Team
- **AI-Agent Modification Risk**: MEDIUM. Complex Layered Memory architecture needs careful state management.
"""

# PHASE 8: AI AGENT OPERATING SYSTEM RULES
FILES["AGENT_GUARDRAILS.md"] = """# AI Agent Operating System Rules

## Forbidden Edits
1. Do NOT modify JWT validation logic without explicit human approval.
2. Do NOT remove `request_id` from any telemetry payload.
3. Do NOT downgrade database transaction isolation levels.
4. Do NOT use `print()` for logging; use structured `logger.info()`.

## Mandatory Testing Protocols
- Any change to `engine.py` MUST be accompanied by updates to `test_route.py` and `test_payments_routing.py`.
- Run `pytest tests/billing/` before proposing any changes to `plan_config.py`.

## Routing Modification Protocol
- When adding a new provider, you MUST implement `predict_latency`, `estimate_cost`, and `stream_generator` in the adapter.
- Update `provider_registry.py` and `LATENCY_SLO_MS` constraints.
"""

# PHASE 9: PROVIDER ADAPTER INTELLIGENCE
FILES["PROVIDER_ADAPTERS.md"] = """# Provider Adapter Intelligence

## `openai_adapter.py`
- **Streaming**: Server-Sent Events (SSE).
- **Token Accounting**: Uses `tiktoken` locally for exact stream tracking.
- **Retry Logic**: Tenacity, exponential backoff, max 3 retries.
- **Failover**: Falls back to Anthropic on 429/500.

## `anthropic_adapter.py`
- **Streaming**: Native Anthropic SDK streams.
- **Token Accounting**: Header-based `anthropic-usage` parsing.
- **Quirks**: Strict alternating User/Assistant roles required. Adapter normalizes prompt chains automatically.

## `groq_adapter.py`
- **Latency Profile**: Ultra-low (<300ms TTFT).
- **Cost Profile**: Highly optimized. Used for `cheap` tier and emergency low-balance routing.
- **Rate Limits**: Aggressive. Adapter implements preemptive token bucket local tracking to avoid 429s.

## `gemini_adapter.py`
- **Context Window**: Massive (1M+ tokens).
- **Usage**: Selected by router for massive codebase indexing tasks.
"""

# PHASE 10: TELEMETRY + OBSERVABILITY INTELLIGENCE
FILES["TELEMETRY_SCHEMA.md"] = """# Telemetry & Observability Schema

## 1. `routing_decision` Event
- **Producer**: `AIRoutingEconomicsEngine`
- **Consumer**: ClickHouse ingestion pipeline & `AnalyticsDashboard.jsx` (via WebSockets).
- **Persistence**: 90-day hot storage, 3-year cold storage (S3).
- **Business Usage**: Populates the "Efficiency Tax" ROI dashboard proving savings to enterprise clients.
- **Payload**:
```json
{
  "event_type": "routing_decision",
  "request_id": "uuid",
  "tenant_id": "uuid",
  "selected_provider": "anthropic",
  "model": "claude-3.5-sonnet",
  "cache_status": "MISS",
  "compression_saved_tokens": 10420,
  "cost_saved_usd": 0.031,
  "latency_ms": 1800,
  "margin_pct": 42.5
}
```

## Metrics Cardinality Risks
- High cardinality risk on `request_id` if used as a Prometheus label. `request_id` MUST ONLY be logged, never used as a metric tag. Prometheus labels are strictly limited to `provider`, `model`, `tier`, and `degraded`.
"""

# PHASE 11: CREATE THE SYSTEM KERNEL FILE
FILES["AI_SYSTEM_BRAIN.md"] = """# 🧠 AI SYSTEM BRAIN (MASTER INTELLIGENCE)

**MANDATORY FIRST READ FOR ALL AUTONOMOUS AGENTS**

## Platform Mission
To provide an Enterprise AI Inference Operating System that decouples intelligence from the underlying model providers, allowing businesses to optimize costs, latency, and reliability through intelligent routing and semantic caching.

## Architecture Philosophy
- **Intelligence over Compute**: We monetize the *routing* and *caching* layers (Efficiency Tax), not the raw token generation.
- **Fail Gracefully**: If a high-tier model fails, instantly cascade to a mid-tier model. If a DB fails, queue telemetry in memory. Inference must NEVER fail due to auxiliary system outages.

## Monetization Strategy
- **BYOK (Bring Your Own Key)**: Power users supply their own API keys. We charge a flat SaaS fee for the advanced routing, compression, and enterprise guardrails.
- **ROI Dashboards**: We explicitly track `cost_saved_usd` per request via the Compression Router and Cache Router to visually prove our value to the buyer.

## Core Execution Flow
1. Edge Gateway (Rate limiting, JWT Auth).
2. Tenancy & Quota Check (WalletGuard).
3. 6-Layer Routing Pipeline (Cache -> Compress -> Safety -> Econ -> Reliability).
4. Multi-model Execution (Streaming).
5. Asynchronous Telemetry & Ledger Sync (Redis -> Postgres).

## Technical Debt Map
1. **Ledger Sync Worker**: Currently runs on a cron-like schedule. Needs migration to a true event-driven architecture to prevent micro-batch delays.
2. **Provider Adapters**: Lack unified structured output (JSON schema) enforcement logic.

## AI Operating Constraints
- **Do not assume state**: The API is entirely stateless.
- **Preserve Idempotency**: All ledger, billing, and cache operations must be safely retryable.
- **Respect Boundaries**: Frontend code must never import backend config. Extension code must use explicit typed RPC contracts to talk to the backend.

## Long-term Inference OS Vision
The ultimate goal is to abstract the LLM entirely. The user submits a "Goal" and the Inference OS dynamically spins up sub-agents, selects models on the fly based on real-time spot pricing, aggregates the context, and returns the result with an absolute guarantee of optimal margin and latency.
"""

# PHASE 7: ADRs
ADRS = {
    "ADR-001-byok-transition.md": """# ADR 001: Bring Your Own Key (BYOK) Transition

## Problem Statement
The platform was absorbing raw API costs, leading to negative margins on power users. Token markups are a race to the bottom.

## Decision Made
Transition to a BYOK model. Users pay a flat subscription for the "Inference OS" features (Routing, Caching, Context Compression) and plug in their own OpenAI/Anthropic keys for raw compute.

## Tradeoffs
- Pros: Eliminates variable COGS risk. Aligns business incentives with user incentives (both want to minimize tokens).
- Cons: Higher friction onboarding.
""",

    "ADR-002-routing-pipeline.md": """# ADR 002: 6-Layer Routing Pipeline

## Problem Statement
The original 14-rule monolithic decision tree in `engine.py` became unmaintainable and impossible to unit test effectively.

## Decision Made
Refactor into a strict Chain of Responsibility pattern.
Layers: Cache -> Compress -> Safety -> Economics -> Reliability.

## Scalability Impact
Allows horizontal scaling of individual layers (e.g., dedicating specific workers just for the semantic caching layer).
"""
}

def generate_docs():
    for filename, content in FILES.items():
        filepath = os.path.join(AI_DIR, filename)
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(content.strip())
            
    for filename, content in ADRS.items():
        filepath = os.path.join(ADR_DIR, filename)
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(content.strip())

    print(f"Successfully generated {len(FILES) + len(ADRS)} deep architecture intelligence files in {AI_DIR}.")

if __name__ == "__main__":
    generate_docs()
