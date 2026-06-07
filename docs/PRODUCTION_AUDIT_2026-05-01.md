# Production Audit and Hardening Plan - 2026-05-01

Scope audited: Python API, worker queue, billing/cost accounting, governance UI/API, React frontend, browser extension, VS Code extension, auth/authz, LLM routing/compression, observability, chaos/stability controls, infra hooks, and tests.

Verification commands run:

```powershell
python -c "import api; print('api import ok')"
python -c "import routers.governance; print('governance import ok')"
python -m pytest tests/test_cost_ledger.py tests/test_tenant_isolation_enforcement.py tests/test_queue_retry_dlq.py -q
```

Result: all three failed before test execution. `api.py` imports names missing from `services.trace_context`; `routers.governance` imports `get_db` from the wrong module.

## A. System Scorecard

| Category | Score | Reason |
|---|---:|---|
| Backend | 2/10 | Application import fails; execution pipeline exists but is not deployable. |
| Billing correctness | 3/10 | Row locks exist, but cost enforcement is split, non-idempotent under DB uniqueness gaps, and ledger writes can be dropped. |
| Security | 4/10 | JWT verification is reasonable, but frontend and extensions use unsafe/manual token paths and several controls fail open. |
| Stability | 5/10 | Stability, phase lag, equilibrium, and chaos controllers exist, but several are background-only and not proven in the critical request path. |
| Cost efficiency | 6/10 | Token counting, compression, semantic cache, model routing, and quality gates exist, but before/after economics are estimate-heavy and not reconciled to provider usage. |
| Observability | 5/10 | Trace stores, decision traces, RED metrics, and dashboards exist, but import breakage and inconsistent trace APIs prevent reliable end-to-end correlation. |
| Extensions | 3/10 | Browser token handling is in-memory in background but message authorization is weak; VS Code extension has no secure auth flow. |
| Overall | 3/10 | Not deployable as-is; several production-grade pieces are present but not consistently wired or verified. |

## B. Critical Issues (P0)

1. API does not start.
   Evidence: `api.py:54` imports `extract_from_headers`, `TraceContext`, and `configure_trace_logging` from `services.trace_context`, but `services/trace_context.py` only defines `TraceContextMiddleware`, `get_trace_id`, `set_trace_id`, and response helpers. `middleware/tracing.py:9` imports the same missing symbols plus `set_user_id` and `set_tenant_id`. Import command fails with `ImportError: cannot import name 'extract_from_headers'`.
   Impact: no backend, no auth, no billing, no UI API, no worker tests. This is a release blocker.
   Fix required: consolidate trace API. Either restore compatibility functions/classes in `services.trace_context` or update `api.py` and `middleware/tracing.py` to use `TraceContextMiddleware`, `get_trace_id`, and `set_trace_id`. Add an import smoke test.

2. Governance router does not import and is mounted at the wrong URL.
   Evidence: `routers/governance.py:32` imports `get_db` from `database.models`, but `get_db` exists in `dependencies.py`. The router has `prefix="/governance"` at `routers/governance.py:39`, while `api.py:573` mounts it with `prefix="/api/governance"`, producing `/api/governance/governance/*`; the frontend client calls `/api/governance/*`.
   Impact: governance dashboard, audit logs, control plane, cost reconciliation, drift, chaos, and reliability endpoints are unavailable.
   Fix required: import `get_db` from `dependencies`, mount the router once at `/api`, or remove the router-level prefix and mount at `/api/governance`. Add route-contract tests for every governance endpoint used by `frontend/src/lib/governanceApi.js`.

3. Billing hot path can fail at runtime and/or charge inconsistently.
   Evidence: `governance_service.py:109` and `governance_service.py:167` reference `CostLedger`, but `CostLedger` is not imported at the top of that file. `services/policy_engine.py:64` calls `governance.consume_prompt()` before execution, and `workers/arq_worker.py:75` calls it again during result persistence. `workers/arq_worker.py:96-98` also records a second ledger entry through `CostLedgerService`.
   Impact: authenticated requests can fail before execution; async jobs can double charge; quota and ledger can diverge.
   Fix required: import `CostLedger`, make `request_id` mandatory from edge to worker, add a unique `(org_id, request_id)` constraint, and enforce a single cost owner. Recommended owner: a Postgres transaction that reserves estimated cost before execution and finalizes actual cost after execution with idempotent upsert semantics.

4. Cost ledger entries are explicitly droppable.
   Evidence: `services/cost_ledger_service.py:83` logs and drops entries when the in-process queue is full; `services/cost_ledger_service.py:146` drops entries on DB write timeout. The file comments describe cost data as non-critical, which conflicts with the objective.
   Impact: dropped ledger events create undercharging, audit gaps, and unreconcilable accounting.
   Fix required: replace in-memory best-effort ledger queue with durable outbox table or Redis Stream with consumer groups and DLQ. If the durable ledger cannot accept a charge, fail closed or reserve in Postgres before running the LLM.

5. Hard spend ceiling is not atomic in the live policy path.
   Evidence: `services/policy_engine.py:120-126` reads `budget_usd:{subject}` from Redis and checks `spent + estimated_cost`; no atomic increment/reservation follows. Stronger modules exist (`services/atomic_cost_enforcer.py`, `services/sharded_cost_accounting.py`) but are not used by `ExecutionPolicyEngine.pre_execution_policy`.
   Impact: concurrent requests can pass the same budget check and overspend.
   Fix required: wire `ShardedCostEnforcer` or `AtomicCostEnforcer` into `pre_execution_policy`, using `(org_id, period, request_id)` idempotency and an estimated reservation/finalization lifecycle.

## C. High Priority Issues (P1)

1. Source-of-truth drift.
   Billing truth is split across `Subscription.quota_used`, `UsageRecord`, `BillingLedger`, `CostLedger`, Redis `budget_usd:*`, `budget_counters`, and `budget_shards`. Define Postgres as authoritative and Redis as cache only.

2. RLS is incomplete/inconsistent.
   `alembic/versions/0004_tenant_isolation_hardening.py` enables RLS but creates no policies. `db/rls_policies.sql` references `tenant_id` and `app.current_tenant`, while application code binds `org_id` and `app.current_org_id`.

3. Idempotency degrades under Redis failure.
   `middleware/idempotency.py` processes normally when Redis is unavailable. This is acceptable for low-risk endpoints but not billing/LLM execution. Mutating paid endpoints need DB idempotency, not cache idempotency.

4. Tenant rate limiting fails open.
   `middleware/tenant.py:73` logs rate-limit errors and allows by default. For paid AI generation and extension endpoints, fail closed or route to a constrained degraded quota.

5. Frontend auth state is inconsistent.
   `frontend/src/contexts/AuthContext.jsx:103` reads manual `localStorage.auth_token`; `frontend/src/lib/governanceApi.js:14` reads `sessionStorage.access_token`; several components read `localStorage.access_token`. Use a single Supabase session provider and never rely on manually injected localStorage tokens outside tests.

6. Browser extension message surface is weak.
   `extension/public/background.js:346` accepts runtime messages for auth/session and API calls without validating sender origin, tab URL, or message capability. Content scripts are limited to known hosts, but background should still bind requests to allowed senders and current user/org.

7. VS Code extension has no secure auth flow.
   `extension-vscode/src/store.ts:31-87` stores `jwtToken` only in Zustand memory; `extension-vscode/src/api.ts:188-190` uses that token if present, but there is no SecretStorage-backed login/refresh path.

8. Governance control endpoints need stronger role and rate controls.
   The router dependency uses `require_admin_role`, but endpoints such as `/drift/correct`, `/chaos/run`, and `/cost/reconcile` have no per-action confirmation, preview token, or bounded blast-radius controls beyond global admin auth.

## D. Architecture Corrections

1. Enforce this request pipeline in code, not comments:
   `Authenticate -> Tenant bind -> DB idempotency/reservation -> Policy -> Stability -> Shadow/Pareto -> Cost reservation -> Execute -> Safety filter -> Finalize ledger -> Persist trace`.

2. Define truth ownership:
   Billing, usage, ledger, reservations: Postgres.
   Cache, rate-limit counters, queue state, dashboard aggregates: Redis.
   Policy and stability settings: versioned config with audit log and rollback.
   Job events: Redis Stream or Postgres event table, not ephemeral lists only.

3. Collapse billing paths:
   Remove pre-execution `consume_prompt` as a final charge. Replace with `reserve_cost(request_id)` and `finalize_cost(request_id, provider_usage)`.
   Use unique `(org_id, request_id)` for `cost_ledger`, `usage_records`, and `reservations`.

4. Fix governance routing:
   Make API routes match frontend route constants. Add CI route discovery assertions to prevent prefix drift.

5. Make extensions zero-trust:
   Browser extension: keep access token in background memory, use refresh via secure provider, validate sender tab URL, never accept auth-setting messages from content scripts.
   VS Code: use `context.secrets` for refresh token or device-code session; short-lived access token in memory only.

## E. Cost Optimization Report

Current positives:
   `services/token_counter.py` is intended as unified token estimation. `services/pipeline_service.py:141-171` does adaptive compression and caps high-complexity compression. `services/pipeline_service.py:172-217` does semantic cache lookup with intent matching. `services/pipeline_service.py:228-249` skips optimizer when baseline score is already perfect. `services/pipeline_service.py:301-358` emits token and cost estimate fields.

Current gaps:
   Cost admission uses rough estimates before execution and Redis budget reads; actual provider usage is not the authoritative billing input. Compression ratio compares input tokens to output prompt tokens, not original-context-to-final-context consistently. Cache hit rate is not tied to false-positive or quality regression cost. Model routing does not prove cost/quality Pareto against golden datasets in the hot path.

Implementable improvements:
   Add per-request token ledger: original_input_tokens, compressed_input_tokens, prompt_builder_tokens, provider_prompt_tokens, provider_completion_tokens, cached_tokens_saved.
   Store compression decision and quality delta in `cost_ledger.cost_breakdown`.
   Route by budget tier using bounded policy: cheap model only if predicted quality >= threshold from golden data; otherwise compress first, then route.
   Add nightly report: top repeated prompts, semantic cache hit/miss/false-positive rate, average compression by workflow, cost per successful task.

## F. Security Report

Attack surface:
   Public API routes, Supabase JWT validation, tenant/org headers, Redis-backed idempotency/rate limits, governance admin controls, browser extension content scripts/background service worker, VS Code webview, queue payloads, LLM prompt/input/output, webhook/payment paths.

Vulnerabilities:
   Startup import failures disable every control.
   Client-side token fallbacks in localStorage/sessionStorage increase XSS blast radius.
   Governance route prefix/import bugs hide control-plane failures from users.
   Rate limiting and idempotency fail open on Redis failure.
   Browser background message handler does not validate sender capabilities per command.
   VS Code extension lacks secure storage and refresh.
   RLS policy scripts do not match application tenant fields.
   Ledger queue drops break SOC2-style auditability.

Mitigations:
   Import smoke test in CI, followed by route-contract tests.
   Remove localStorage token fallbacks from production builds.
   Add strict CSP/no inline script where feasible; keep VS Code nonce but remove unsafe inline styles over time.
   Fail closed for paid-generation rate limits and idempotency when Redis is down unless DB idempotency is active.
   Add sender URL checks and command allowlists in browser background.
   Use VS Code SecretStorage and explicit login/device-code flow.
   Enforce Postgres RLS using `org_id = current_setting('app.current_org_id')`.

## G. Final Readiness Verdict

Verdict: NOT READY.

The system is not staging-ready because the API and governance router fail import. It is not production-ready because billing correctness and hard spend ceilings are not atomically enforced in the live path. It is not enterprise-ready because token handling, extension auth, RLS, durable ledger guarantees, and SOC2-style traceability are incomplete.

Minimum promotion gates:
1. `python -c "import api"` and governance import pass in CI.
2. All frontend/governance routes resolve and require intended auth.
3. Billing reservation/finalization is single-owner, Postgres-authoritative, idempotent, and covered by 100+ concurrent request tests.
4. Ledger writes are durable and never silently dropped.
5. Redis outage, DB latency, queue saturation, and worker crash chaos runs prove no data loss and bounded degradation.
6. Browser and VS Code extensions use secure token storage/refresh and sender validation.
7. Trace ID appears in request logs, queue job, cost ledger, provider call metadata, and user-visible decision trace.
