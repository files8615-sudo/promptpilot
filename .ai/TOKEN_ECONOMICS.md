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