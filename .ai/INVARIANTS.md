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