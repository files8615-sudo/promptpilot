# Prompt Intelligence System - Compressed Context

## 🎯 Project Purpose
Enterprise-grade platform for AI prompt analysis, optimization, and lifecycle management. Transforms raw user inputs into high-performance prompts using heuristic analysis, multi-stage LLM optimization (OpenAI, Anthropic, Replicate), and automated compliance enforcement.

## 🏗️ Architecture
- **Frontend**: React (Vite) - Auth, real-time analytics dashboard, interactive results.
- **Backend**: FastAPI - REST API, WebSockets, background tasks (Celery/Redis).
- **Data Layer**: PostgreSQL (SQLAlchemy Async), Redis (distributed caching, rate-limiting, PubSub).
- **Engine**: Modular pipeline: `Request` → `HeuristicAnalysis` → `Composer` → `LLMEnhancer` → `Evaluator` → `ModeComplianceGate`.
- **Infrastructure**: Dockerized (API + Worker), K8s ready (liveness/readiness probes, Prometheus metrics).

## 🔑 Key Modules
- `main.py`: Core logic; `PromptOptimizer` (iterative improvement) and `PromptSuggestionAgent` (mode routing).
- `api.py`: System entry; handles lifecycles, middleware (RED metrics, trace-id, admission gates), and global state.
- `auth.py`: JWT management; integrates with Supabase (JWKS) or local auth.
- `llm_service.py`: Provider abstraction layer; manages API resilience and token usage.
- `governance_service.py`: Subscription/plan enforcement and audit logging.
- `services/analyzer.py`: Heuristic analysis (task type, complexity, risk detection).
- `services/composer.py`: Structured prompt construction (objective, persona, data contracts).
- `services/evaluator.py`: Multi-criteria scoring (0-100) and rubric validation.
- `services/adaptive_router.py`: Dynamic LLM routing based on cost, latency, and performance feedback.
- `shared_state.py`: Global Pydantic schemas and shared Redis client management.

## 📡 API Endpoints
- **Auth**: `/auth/register`, `/auth/login`, `/auth/refresh` (JWT-based).
- **Core**: `POST /analyze-prompt` (Analysis + Optimization), `GET /user/analyses` (History).
- **Ops**: `GET /health` (Deep check), `GET /metrics` (Prometheus), `GET /system/status` (Circuit breakers/Cache stats).
- **Real-time**: `WS /ws/analytics` (Live system metrics fan-out).
- **Billing**: `GET /user/subscription`, `GET /usage` (Quota tracking).

## ⚠️ Known Issues & Scaling
- **Redis Dependency**: System degrades to local fallbacks if Redis is unreachable (managed by `redis_client_wrapper`).
- **LLM Latency**: Multi-iteration optimization takes 2-5s; mitigated by `FAST` mode and semantic caching.
- **Database**: High-concurrency requires connection pooling (implemented in `AsyncSessionLocal`).
- **Token Reduction**: Target 35-45% reduction via `PromptCompressionPolicy` to minimize upstream costs.

## 🔗 Module Relationships
- `api.py` depends on `routers/*` for feature isolation.
- `main.py` orchestrates `services/*` to fulfill `/analyze-prompt` requests.
- `auth.py` protects all `routers` via `Depends(get_current_user_required)`.
- `DatabaseService` (database/service.py) is the primary I/O gate for `SQLAlchemy` models.
- `shared_state.py` provides the source-of-truth schemas for all inter-module communication.

---
*Max 1500 tokens | High-density only | Version 2.1.0*
