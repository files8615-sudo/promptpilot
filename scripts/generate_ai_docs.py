import os
import json

AI_DIR = os.path.join(os.getcwd(), ".ai")
os.makedirs(AI_DIR, exist_ok=True)

SECTIONS = """
## Purpose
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
## Cost implications
"""

FILES = {
    "SYSTEM_OVERVIEW.md": """# System Overview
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
""",

    "ARCHITECTURE_MAP.md": """# Architecture Map

## Overview
- **Frontend**: React, Vite, Tailwind.
- **Backend**: FastAPI, Python 3.8+.
- **Database**: PostgreSQL (relational), Redis (caching/websockets), SQLite/VectorDB (Semantic Cache).
- **Routing**: 6-Layer Chain of Responsibility.
- **Extensions**: VS Code Extension (Layered Memory architecture).

## Data flow
`Frontend (JWT Auth)` -> `FastAPI /api/*` -> `Middleware (dependencies.py)` -> `Routing Engine` -> `LLM Integration`.
""",

    "MONOREPO_MAP.md": """# Monorepo Map

## Structure
- `/api.py`, `/main.py`: Core FastAPI entrypoints.
- `/services/`: Business logic (billing, routing, caching).
- `/frontend/`: React single page application.
- `/extension/`, `/extension-vscode/`: Editor integrations.
- `/database/`: SQLAlchemy models and Alembic migrations.
- `/observability/`: Telemetry, Prometheus metrics.
""",

    "BACKEND_INDEX.md": """# Backend Index
FastAPI implementation with strict dependency injection.
- Entry: `main.py` -> `api.py`
- Core Engine: `services/routing/engine.py`
- Auth: `auth.py`, `dependencies.py`
- Billing: `services/plan_config.py`
""",

    "FRONTEND_INDEX.md": """# Frontend Index
React application using Vite.
- Entry: `src/App.jsx`
- Auth: `AuthContext.jsx`
- Core views: `PricingView.jsx`, `AnalyticsDashboard.jsx`
""",

    "EXTENSIONS_INDEX.md": """# Extensions Index
VS Code and Browser Extensions.
- Architecture: Layered Memory
- SupervisorAgent for token-optimized context pruning.
""",

    "AUTH_SYSTEM.md": """# Authentication System
JWT-based authentication.
- Dependencies: `passlib`, `PyJWT`
- Token format: Bearer JWT.
- Expiration: Configurable via `JWT_EXPIRATION_HOURS`.
- Security: Role-based Access Control (RBAC) ready.
""",

    "BILLING_SYSTEM.md": """# Billing System
- Plans: FREE, PRO, PRO_PLUS.
- Pricing logic defined in `services/plan_config.py`.
- Features "Efficiency Tax" BYOK model.
""",

    "PAYMENT_GATEWAYS.md": """# Payment Gateways
Integration with Stripe (or equivalent) for subscriptions and token top-ups.
Webhook handling for idempotent ledger updates.
""",

    "SUBSCRIPTION_LOGIC.md": """# Subscription Logic
Limits controlled by `PlanQuotas` and `CostCeilings`.
Downgrade policies handle users exceeding budgets gracefully.
""",

    "ROUTING_ENGINE.md": """# Routing Engine
Located in `services/routing/engine.py`.
14-rule decision tree evolving into a 6-layer Chain of Responsibility:
1. Cache Router
2. Compression Router
3. Safety/QoS Router
4. Economics Router
5. Reliability Router
""",

    "AI_PIPELINE.md": """# AI Pipeline
End-to-end flow from prompt ingestion to LLM output.
Includes context pruning, prompt compression, and semantic routing.
""",

    "MODEL_ROUTING.md": """# Model Routing
Margin-aware provider selection (e.g., Groq vs Gemini vs Claude).
Evaluates cost, margin, and LTV before selecting high-tier models.
""",

    "DATABASE_SCHEMA.md": """# Database Schema
Users, PromptAnalysis, UserFeedback.
Tripartite ledger: Financial, Energy, Usage.
""",

    "API_CONTRACTS.md": """# API Contracts
REST and WebSocket definitions.
Standardized JSON responses with detailed compliance metrics.
""",

    "SECURITY_MODEL.md": """# Security Model
- API endpoints protected by JWT dependencies.
- Enterprise guardrails (OPA policies).
- PII scrubbing in routing pipeline.
""",

    "OBSERVABILITY.md": """# Observability
- Prometheus metrics (`routing_decision_total`).
- Real-time WebSockets (`/ws/analytics`).
- `RoutingDecisionV2` telemetry events.
""",

    "DEPLOYMENT_INFRA.md": """# Deployment Infrastructure
- Docker containerization.
- K8s / Cloud Run architecture.
- Redis streams for background processing.
""",

    "AGENT_OPERATIONS.md": """# Agent Operations
Support for autonomous coding agents via the extension layer.
Limits governed by `max_agent_loops` in plan config.
""",

    "BUSINESS_LOGIC.md": """# Business Logic
Monetizing scale and optimization via the "Efficiency Tax" model.
""",

    "EVENT_SYSTEMS.md": """# Event Systems
Redis pub/sub and streams.
Used for telemetry broadcasting and durable ledger updates.
""",

    "CACHE_ARCHITECTURE.md": """# Cache Architecture
- L1: Exact match (Redis)
- L2/L3: Semantic Cache (Vector DB / Local SQLite)
Reduces API costs by serving similar queries from cache.
""",

    "QUEUE_WORKERS.md": """# Queue Workers
Background tasks for heavy telemetry aggregation and cost ledger sync.
""",

    "REALTIME_SYSTEMS.md": """# Realtime Systems
WebSocket endpoints pushing `EVT_ROI_UPDATED` and other events to the Analytics Dashboard.
""",

    "FEATURE_FLAGS.md": """# Feature Flags
Defined in `services/plan_config.py`. Controls reasoning mode, agent mode, BYOK, etc.
""",

    "ENVIRONMENT_VARIABLES.md": """# Environment Variables
Defined in `.env`.
Key vars: `ROUTING_MARGIN_FLOOR_PCT`, `DATABASE_URL`, `JWT_SECRET_KEY`.
""",

    "FAILURE_RECOVERY.md": """# Failure Recovery
Fallback chains dynamically built during routing. If primary fails, seamless failover to secondary provider.
""",

    "SCALING_STRATEGY.md": """# Scaling Strategy
Stateless API servers, centralized Redis caching, read-replicas for telemetry analytics.
""",

    "COST_OPTIMIZATION.md": """# Cost Optimization
Margin-aware routing ensures per-request profitability.
Semantic caching prevents redundant expensive LLM calls.
BYOK (Bring Your Own Key) shifts compute costs to power users.

## Current Weaknesses
Heavy-user abuse vectors if caching fails or BYOK is bypassed.

## Opportunities
Monetize the L1/L2 semantic cache speedup for enterprise users.
""",

    "CONTRIBUTING_AI.md": """# Contributing for AI Agents
Rules for AI agents (Cursor, Copilot, Claude):
1. Always parse `services/plan_config.py` when touching limits.
2. Routing logic MUST go through `AIRoutingEconomicsEngine`.
3. Do not bypass middleware auth.
""",

    "INFERENCE_OS_READINESS.md": """# Inference OS Readiness
Analysis of migration from wrapper to Inference OS.
- Margin controls: ACTIVE
- BYOK support: PENDING FULL FRONTEND ROLLOUT
- 6-Layer Pipeline: PARTIALLY IMPLEMENTED
"""
}

def generate_docs():
    for filename, base_content in FILES.items():
        filepath = os.path.join(AI_DIR, filename)
        # Ensure all required sections are present
        content = base_content
        for section in SECTIONS.strip().split('\\n'):
            if section and section not in content:
                content += f"\\n{section}\\nTo be implemented.\\n"
        
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(content)

    print(f"Successfully generated {len(FILES)} AI architecture files in {AI_DIR}.")

if __name__ == "__main__":
    generate_docs()
