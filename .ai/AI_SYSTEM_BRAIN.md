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