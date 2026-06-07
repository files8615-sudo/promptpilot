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