# Complete AI Architecture Knowledge Base

<!-- BEGIN AGENT_GUARDRAILS.md -->
# AI Agent Operating System Rules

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
<!-- END AGENT_GUARDRAILS.md -->

---

<!-- BEGIN AGENT_OPERATIONS.md -->
# Agent Operations
Support for autonomous coding agents via the extension layer.
Limits governed by `max_agent_loops` in plan config.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END AGENT_OPERATIONS.md -->

---

<!-- BEGIN AI_MUTATION_POLICY.md -->
# AI Agent Mutation Policy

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
<!-- END AI_MUTATION_POLICY.md -->

---

<!-- BEGIN AI_PIPELINE.md -->
# AI Pipeline
End-to-end flow from prompt ingestion to LLM output.
Includes context pruning, prompt compression, and semantic routing.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END AI_PIPELINE.md -->

---

<!-- BEGIN AI_SYSTEM_BRAIN.md -->
# 🧠 AI SYSTEM BRAIN (MASTER INTELLIGENCE)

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
<!-- END AI_SYSTEM_BRAIN.md -->

---

<!-- BEGIN API_CONTRACTS.md -->
# API Contracts
REST and WebSocket definitions.
Standardized JSON responses with detailed compliance metrics.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END API_CONTRACTS.md -->

---

<!-- BEGIN ARCHITECTURE_MAP.md -->
# Architecture Map

## Overview
- **Frontend**: React, Vite, Tailwind.
- **Backend**: FastAPI, Python 3.8+.
- **Database**: PostgreSQL (relational), Redis (caching/websockets), SQLite/VectorDB (Semantic Cache).
- **Routing**: 6-Layer Chain of Responsibility.
- **Extensions**: VS Code Extension (Layered Memory architecture).

## Data flow
`Frontend (JWT Auth)` -> `FastAPI /api/*` -> `Middleware (dependencies.py)` -> `Routing Engine` -> `LLM Integration`.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END ARCHITECTURE_MAP.md -->

---

<!-- BEGIN AUTH_SYSTEM.md -->
# Authentication System
JWT-based authentication.
- Dependencies: `passlib`, `python-jose`
- Token format: Bearer JWT.
- Expiration: Configurable via `JWT_EXPIRATION_HOURS`.
- Security: Role-based Access Control (RBAC) ready.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END AUTH_SYSTEM.md -->

---

<!-- BEGIN BACKEND_INDEX.md -->
# Backend Index
FastAPI implementation with strict dependency injection.
- Entry: `main.py` -> `api.py`
- Core Engine: `services/routing/engine.py`
- Auth: `auth.py`, `dependencies.py`
- Billing: `services/plan_config.py`
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END BACKEND_INDEX.md -->

---

<!-- BEGIN BILLING_EXECUTION_FLOW.md -->
# Billing & Ledger Execution Flow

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
<!-- END BILLING_EXECUTION_FLOW.md -->

---

<!-- BEGIN BILLING_SYSTEM.md -->
# Billing System
- Plans: FREE, PRO, PRO_PLUS.
- Pricing logic defined in `services/plan_config.py`.
- Features "Efficiency Tax" BYOK model.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END BILLING_SYSTEM.md -->

---

<!-- BEGIN BUSINESS_LOGIC.md -->
# Business Logic
Monetizing scale and optimization via the "Efficiency Tax" model.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END BUSINESS_LOGIC.md -->

---

<!-- BEGIN CACHE_ARCHITECTURE.md -->
# Cache Architecture
- L1: Exact match (Redis)
- L2/L3: Semantic Cache (Vector DB / Local SQLite)
Reduces API costs by serving similar queries from cache.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END CACHE_ARCHITECTURE.md -->

---

<!-- BEGIN CACHE_INVALIDATION.md -->
# Cache Invalidation Strategy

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
<!-- END CACHE_INVALIDATION.md -->

---

<!-- BEGIN CONTEXT_ENGINEERING.md -->
# Context Engineering & Layered Memory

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
<!-- END CONTEXT_ENGINEERING.md -->

---

<!-- BEGIN CONTRIBUTING_AI.md -->
# Contributing for AI Agents
Rules for AI agents (Cursor, Copilot, Claude):
1. Always parse `services/plan_config.py` when touching limits.
2. Routing logic MUST go through `AIRoutingEconomicsEngine`.
3. Do not bypass middleware auth.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END CONTRIBUTING_AI.md -->

---

<!-- BEGIN COST_OPTIMIZATION.md -->
# Cost Optimization
Margin-aware routing ensures per-request profitability.
Semantic caching prevents redundant expensive LLM calls.
BYOK (Bring Your Own Key) shifts compute costs to power users.

## Current Weaknesses
Heavy-user abuse vectors if caching fails or BYOK is bypassed.

## Opportunities
Monetize the L1/L2 semantic cache speedup for enterprise users.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END COST_OPTIMIZATION.md -->

---

<!-- BEGIN DATABASE_SCHEMA.md -->
# Database Schema
Users, PromptAnalysis, UserFeedback.
Tripartite ledger: Financial, Energy, Usage.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END DATABASE_SCHEMA.md -->

---

<!-- BEGIN DEPLOYMENT_INFRA.md -->
# Deployment Infrastructure
- Docker containerization.
- K8s / Cloud Run architecture.
- Redis streams for background processing.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END DEPLOYMENT_INFRA.md -->

---

<!-- BEGIN ENVIRONMENT_VARIABLES.md -->
# Environment Variables
Defined in `.env`.
Key vars: `ROUTING_MARGIN_FLOOR_PCT`, `DATABASE_URL`, `JWT_SECRET_KEY`.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END ENVIRONMENT_VARIABLES.md -->

---

<!-- BEGIN EVENT_SYSTEMS.md -->
# Event Systems
Redis pub/sub and streams.
Used for telemetry broadcasting and durable ledger updates.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END EVENT_SYSTEMS.md -->

---

<!-- BEGIN EXTENSIONS_INDEX.md -->
# Extensions Index
VS Code and Browser Extensions.
- Architecture: Layered Memory
- SupervisorAgent for token-optimized context pruning.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END EXTENSIONS_INDEX.md -->

---

<!-- BEGIN FAILURE_RECOVERY.md -->
# Failure Recovery
Fallback chains dynamically built during routing. If primary fails, seamless failover to secondary provider.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END FAILURE_RECOVERY.md -->

---

<!-- BEGIN FAILURE_SCENARIOS.md -->
# Distributed Failure Scenarios & Propagation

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
<!-- END FAILURE_SCENARIOS.md -->

---

<!-- BEGIN FEATURE_FLAGS.md -->
# Feature Flags
Defined in `services/plan_config.py`. Controls reasoning mode, agent mode, BYOK, etc.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END FEATURE_FLAGS.md -->

---

<!-- BEGIN FRONTEND_INDEX.md -->
# Frontend Index
React application using Vite.
- Entry: `src/App.jsx`
- Auth: `AuthContext.jsx`
- Core views: `PricingView.jsx`, `AnalyticsDashboard.jsx`
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END FRONTEND_INDEX.md -->

---

<!-- BEGIN INFERENCE_OS_READINESS.md -->
# Inference OS Readiness
Analysis of migration from wrapper to Inference OS.
- Margin controls: ACTIVE
- BYOK support: PENDING FULL FRONTEND ROLLOUT
- 6-Layer Pipeline: PARTIALLY IMPLEMENTED
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END INFERENCE_OS_READINESS.md -->

---

<!-- BEGIN INVARIANTS.md -->
# System Invariants & Do-Not-Break Rules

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
<!-- END INVARIANTS.md -->

---

<!-- BEGIN MARGIN_PROTECTION.md -->
# Margin Protection Architecture

## Core Invariants
1. The platform MUST NOT operate at a negative gross margin for any single tenant over a 24-hour period.
2. High-tier models (GPT-4o, Claude 3.5 Sonnet) are mathematically barred for users whose LTV/CAC ratio is unprofitable, unless they are on BYOK.

## Detection Strategy
- `observability.py` emits `margin_alert` when `projected_margin_pct < 0`.
- Datadog triggers PagerDuty if fleet-wide margin drops below 35% for 10 minutes.

## Recovery Strategy
- Automated fallback to `cheap` tier models (e.g., Llama 3 8B via Groq) which operate at near-zero variable cost.
<!-- END MARGIN_PROTECTION.md -->

---

<!-- BEGIN MODEL_ROUTING.md -->
# Model Routing
Margin-aware provider selection (e.g., Groq vs Gemini vs Claude).
Evaluates cost, margin, and LTV before selecting high-tier models.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END MODEL_ROUTING.md -->

---

<!-- BEGIN MONOREPO_MAP.md -->
# Monorepo Map

## Structure
- `/api.py`, `/main.py`: Core FastAPI entrypoints.
- `/services/`: Business logic (billing, routing, caching).
- `/frontend/`: React single page application.
- `/extension/`, `/extension-vscode/`: Editor integrations.
- `/database/`: SQLAlchemy models and Alembic migrations.
- `/observability/`: Telemetry, Prometheus metrics.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END MONOREPO_MAP.md -->

---

<!-- BEGIN MULTI_TENANT_ISOLATION.md -->
# Multi-Tenant Enterprise Isolation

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
<!-- END MULTI_TENANT_ISOLATION.md -->

---

<!-- BEGIN OBSERVABILITY.md -->
# Observability
- Prometheus metrics (`routing_decision_total`).
- Real-time WebSockets (`/ws/analytics`).
- `RoutingDecisionV2` telemetry events.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END OBSERVABILITY.md -->

---

<!-- BEGIN OWNERSHIP_MAP.md -->
# Monorepo Ownership & Operational Risk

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
<!-- END OWNERSHIP_MAP.md -->

---

<!-- BEGIN PAYMENT_GATEWAYS.md -->
# Payment Gateways
Integration with Stripe (or equivalent) for subscriptions and token top-ups.
Webhook handling for idempotent ledger updates.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END PAYMENT_GATEWAYS.md -->

---

<!-- BEGIN PROVIDER_ADAPTERS.md -->
# Provider Adapter Intelligence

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
<!-- END PROVIDER_ADAPTERS.md -->

---

<!-- BEGIN QUEUE_TOPOLOGY.md -->
# Queue & Async Topology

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
<!-- END QUEUE_TOPOLOGY.md -->

---

<!-- BEGIN QUEUE_WORKERS.md -->
# Queue Workers
Background tasks for heavy telemetry aggregation and cost ledger sync.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END QUEUE_WORKERS.md -->

---

<!-- BEGIN REALTIME_SYSTEMS.md -->
# Realtime Systems
WebSocket endpoints pushing `EVT_ROI_UPDATED` and other events to the Analytics Dashboard.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END REALTIME_SYSTEMS.md -->

---

<!-- BEGIN REAL_DEPENDENCY_GRAPH.md -->
# Core System Dependency & Execution Graphs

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
<!-- END REAL_DEPENDENCY_GRAPH.md -->

---

<!-- BEGIN ROUTING_ECONOMICS_SIMULATION.md -->
# Routing Economics Simulation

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
<!-- END ROUTING_ECONOMICS_SIMULATION.md -->

---

<!-- BEGIN ROUTING_ENGINE.md -->
# Routing Engine
Located in `services/routing/engine.py`.
14-rule decision tree evolving into a 6-layer Chain of Responsibility:
1. Cache Router
2. Compression Router
3. Safety/QoS Router
4. Economics Router
5. Reliability Router
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END ROUTING_ENGINE.md -->

---

<!-- BEGIN RUNTIME_TOPOLOGY.md -->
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
<!-- END RUNTIME_TOPOLOGY.md -->

---

<!-- BEGIN SCALING_STRATEGY.md -->
# Scaling Strategy
Stateless API servers, centralized Redis caching, read-replicas for telemetry analytics.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END SCALING_STRATEGY.md -->

---

<!-- BEGIN SECURITY_MODEL.md -->
# Security Model
- API endpoints protected by JWT dependencies.
- Enterprise guardrails (OPA policies).
- PII scrubbing in routing pipeline.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END SECURITY_MODEL.md -->

---

<!-- BEGIN STREAMING_ARCHITECTURE.md -->
# Streaming Architecture

## SSE Lifecycle (Server-Sent Events)
1. Request hits FastAPI. `engine.decide` selects provider.
2. `ProviderAdapter.stream_generator` yields chunks.
3. FastAPI returns `StreamingResponse`.
4. Disconnect Handling: `asyncio.CancelledError` caught.

## Cost & Token Streaming
- We cannot wait for the final payload to calculate tokens because users frequently cancel generation early.
- **Stream Normalization**: All provider adapters must yield a standardized `(chunk_text, chunk_tokens, is_final)` tuple.
- **Cancellation Propagation**: If the client drops the TCP connection, FastAPI catches the disconnect, sends a cancellation signal to the `ProviderAdapter`, which closes the upstream HTTP connection to Anthropic/OpenAI immediately, preventing further token burn.
<!-- END STREAMING_ARCHITECTURE.md -->

---

<!-- BEGIN SUBSCRIPTION_LOGIC.md -->
# Subscription Logic
Limits controlled by `PlanQuotas` and `CostCeilings`.
Downgrade policies handle users exceeding budgets gracefully.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END SUBSCRIPTION_LOGIC.md -->

---

<!-- BEGIN SYSTEM_OVERVIEW.md -->
# System Overview
This file serves as the root entry point for AI agents exploring the Prompt Intelligence System.
The system is an Enterprise AI Inference Operating System, transitioning from a simple API wrapper to a complex Margin-Aware Routing and Caching pipeline.

## Purpose
To provide a highly scalable, tenant-isolated AI routing layer that optimizes cost (via the Efficiency Tax/BYOK model), latency, and reliability.

## Execution flow
User Request -> React Frontend / VS Code Extension -> FastAPI Backend -> Rate Limiting / Feature Flags -> 6-Layer Routing Pipeline -> LLM Provider -> Response Streaming.

## Critical abstractions
- `AIRoutingEconomicsEngine` (in `services/routing/engine.py`)
- `CostLedger` and `WalletGuard`
- `SemanticCache` (L1 Exact, L2/L3 Semantic)

## Business impact
Shifts the platform from eating API costs to monetizing optimization.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n
<!-- END SYSTEM_OVERVIEW.md -->

---

<!-- BEGIN TELEMETRY_SCHEMA.md -->
# Telemetry & Observability Schema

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
<!-- END TELEMETRY_SCHEMA.md -->

---

<!-- BEGIN THREAT_MODEL.md -->
# Threat Modeling & Security Enclaves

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
<!-- END THREAT_MODEL.md -->

---

<!-- BEGIN TOKEN_ECONOMICS.md -->
# Token Economics & Cost Architecture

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
<!-- END TOKEN_ECONOMICS.md -->

---

<!-- BEGIN adr\ADR-001-byok-transition.md -->
# ADR 001: Bring Your Own Key (BYOK) Transition

## Problem Statement
The platform was absorbing raw API costs, leading to negative margins on power users. Token markups are a race to the bottom.

## Decision Made
Transition to a BYOK model. Users pay a flat subscription for the "Inference OS" features (Routing, Caching, Context Compression) and plug in their own OpenAI/Anthropic keys for raw compute.

## Tradeoffs
- Pros: Eliminates variable COGS risk. Aligns business incentives with user incentives (both want to minimize tokens).
- Cons: Higher friction onboarding.
<!-- END adr\ADR-001-byok-transition.md -->

---

<!-- BEGIN adr\ADR-002-routing-pipeline.md -->
# ADR 002: 6-Layer Routing Pipeline

## Problem Statement
The original 14-rule monolithic decision tree in `engine.py` became unmaintainable and impossible to unit test effectively.

## Decision Made
Refactor into a strict Chain of Responsibility pattern.
Layers: Cache -> Compress -> Safety -> Economics -> Reliability.

## Scalability Impact
Allows horizontal scaling of individual layers (e.g., dedicating specific workers just for the semantic caching layer).
<!-- END adr\ADR-002-routing-pipeline.md -->

---

