# Bugfix Requirements Document — Deployment Readiness Audit

## Introduction

A comprehensive deep analysis of the codebase identified **8 issues blocking or risking production deployment** across security, billing, configuration, CI/CD, and dependency dimensions. The most severe finding is that `.env.production` contains **live production credentials** (database passwords, LLM API keys, Supabase JWT secret, Redis credentials) committed in plaintext to the repository. All 8 issues are catalogued here using the bug condition methodology, with current defective behaviors, expected correct behaviors, and behaviors that must be preserved after fixes.

**Scope of analysis covered:**
- Security: secrets management, auth, CORS, SSRF protection
- Billing: plan enforcement, BYOK quota, pricing consistency
- CI/CD: pipeline coverage, deployment workflow
- Infrastructure: Docker, Kubernetes, database pooling
- Dependencies: pinning, open ranges
- Configuration: environment variables, feature flags
- Error handling: fail-closed patterns, startup validation
- Frontend-backend consistency: pricing, plan data

---

## Bug Analysis

### Current Behavior (Defect)

**Section 1 — CRITICAL: Production Secrets in Version Control**

1.1 WHEN `.env.production` is read from the repository THEN the system exposes live Supabase project URL (`tacxcngpqwlwncqwyjhh.supabase.co`), database connection strings with plaintext passwords (`SAaThE3W8LFieyGx`), Supabase JWT secret, Supabase anon key (JWT), Redis URL with password, OpenAI API key (`sk-proj-bA17...`), Anthropic API key (`sk-ant-api03-jvXh...`), Groq API key (`gsk_ZPDj...`), and Gemini API key in plaintext.

1.2 WHEN `.env.production` is committed THEN the system violates the rule stated in its own header comment: "All real secrets must be injected at runtime via Vault / External Secrets Operator. See k8s/09-secrets-management.yaml for the correct production secrets pattern."

1.3 WHEN `frontend/.env.production` is read from the repository THEN the system exposes the real Supabase project reference (`tacxcngpqwlwncqwyjhh`) in `VITE_SUPABASE_URL` and the real anon key JWT, which — while the anon key is public-by-design — leaks the project identifier and makes the Supabase project permanently identifiable.

1.4 WHEN the Gitleaks `secret-detection` CI job runs on a PR THEN the system does NOT catch the already-committed secrets in `.env.production` because Gitleaks only scans the diff (new commits), not files that were committed before the workflow was added.

---

**Section 2 — HIGH: Open-Range Dependencies Violate Supply-Chain Policy**

2.1 WHEN `requirements.txt` is installed THEN the system installs `cachetools>=5.3.0` (open range), `opentelemetry-api>=1.24.0` (open range), and `opentelemetry-sdk>=1.24.0` (open range), which can silently upgrade to a malicious or breaking version on the next `pip install`.

2.2 WHEN a supply-chain attacker publishes a malicious `cachetools` version >= 5.3.0 THEN the system installs it without warning, because no pinned version constraint blocks the upgrade.

---

**Section 3 — HIGH: Deploy Workflow Has No Database Migration Step**

3.1 WHEN the `deploy.yml` workflow deploys to GKE THEN the system applies Kubernetes manifests and waits for rollout but does NOT run `alembic upgrade head` before or after deployment, meaning new schema migrations are never applied to the production database.

3.2 WHEN a new code release requires a database column that does not exist yet THEN the system fails at runtime with `UndefinedColumn` / `ProgrammingError` exceptions because the migration was skipped.

---

**Section 4 — HIGH: BYOK Free Quota Counter Increment Not Guaranteed After Request**

4.1 WHEN a Free plan BYOK user completes a successful request THEN the system records the BYOK usage counter only if `increment_byok_free_counter()` is called explicitly by the route handler, but this call is NOT enforced by `enforce_plan()` itself — it is an optional post-request side effect that callers can forget to invoke.

4.2 WHEN a route handler calls `enforce_plan(using_byok=True)` but then crashes before calling `increment_byok_free_counter()` THEN the system allows the request to succeed without counting it against the 50 req/month cap, enabling quota bypass through race conditions or handler errors.

---

**Section 5 — MEDIUM: `seed_plans.py` Missing `business` Plan (GAP-2 Partial Fix)**

5.1 WHEN `scripts/seed_plans.py` is run THEN the system seeds `business` plan with `price_inr=Decimal("4999.00")` and `enterprise` with `price_inr=Decimal("9999.00")`, which matches `plan_config.py` — the original GAP-2 prices (₹249/₹830/₹2075) have been corrected. However, the seed script does NOT include the `business` plan's `max_workspaces=15` or enforce the `byok_request_cap` feature flag in the database, meaning the DB record is incomplete relative to `plan_config.py`.

5.2 WHEN the `Plan` table is seeded THEN the system stores only `code`, `name`, `monthly_prompt_limit`, `max_workspaces`, `price_inr`, and `active` — it does NOT store `managed_cost_ceiling_usd`, `rate_limit_per_minute`, or other enforcement-critical fields from `PlanLimits`, meaning enforcement always falls back to the in-memory `plan_config.py` values rather than DB-driven configuration.

---

**Section 6 — MEDIUM: Deploy Workflow Uses `gcloud auth configure-docker` Without Registry Scoping**

6.1 WHEN the `build` job in `deploy.yml` runs `gcloud auth configure-docker` THEN the system configures Docker credentials for all GCR registries globally, rather than the minimal scoped `gcr.io` only, which grants broader-than-necessary credential scope.

6.2 WHEN both `GCP_SA_KEY` and `WIF_PROVIDER` secrets are set THEN the system executes BOTH GCP auth steps (WIF and Key fallback) because the `if` conditions are independent, potentially using a weaker SA key when WIF was intended as the primary auth method.

---

**Section 7 — MEDIUM: CI Pipeline Tests Ignore `tests/e2e/` and `tests/integration/` Against a Real Database**

7.1 WHEN `ci.yml` runs backend tests THEN the system runs only against `sqlite:///./test_prompt_intelligence.db` and explicitly ignores the `tests/e2e/` directory (which is not listed in the pytest command), meaning no end-to-end billing flow, webhook processing, or Razorpay integration is tested in CI against a real Postgres database.

7.2 WHEN the `deploy.yml` test job runs `pytest tests/ -x` against a real Postgres + Redis THEN the system runs all tests but uses `ENV=test` without `SUPABASE_URL` or LLM provider keys, so auth and billing integration tests that require Supabase will silently skip or use stubs.

---

**Section 8 — LOW: `validate_startup_secrets()` Allows Razorpay Test Keys in Staging**

8.1 WHEN `validate_startup_secrets()` runs in `staging` environment THEN the system raises a startup error if `RAZORPAY_KEY_ID` does not start with `rzp_live_`, but `.env.staging` sets `RAZORPAY_KEY_ID=REPLACE_WITH_SECRET_FROM_VAULT` (a placeholder), which means staging can never start without either a live Razorpay key or disabling this check — forcing teams to use live payment keys in staging.

8.2 WHEN the startup secret validator checks `STRIPE_SECRET_KEY` in staging THEN the system blocks startup if a test key (`sk_test_`) is set, but staging should legitimately use Stripe test keys, creating the same live-key-in-staging problem.

---

### Expected Behavior (Correct)

**Section 2 — CRITICAL: Production Secrets Must Never Appear in VCS**

2.1 WHEN `.env.production` is read from the repository THEN the system SHALL contain only placeholder values matching the `.env.example` pattern (e.g., `DATABASE_URL=postgresql://postgres.YOUR_PROJECT_REF:REPLACE_WITH_VAULT_SECRET@...`), with a header comment directing operators to Vault / GitHub Secrets for real values.

2.2 WHEN `.env.production` was previously committed with real secrets THEN the system SHALL have all exposed credentials rotated: Supabase project credentials regenerated, all LLM API keys revoked and reissued, Redis password rotated, and `SECRET_KEY` / `AUDIT_LOG_HMAC_SECRET` regenerated.

2.3 WHEN `frontend/.env.production` is read from the repository THEN the system SHALL use a placeholder project reference (e.g., `VITE_SUPABASE_URL=https://YOUR_PROJECT_REF.supabase.co`) with the real URL injected at CI build time via GitHub Secrets.

2.4 WHEN Gitleaks runs in CI THEN the system SHALL detect any future accidental commit of the real Supabase project URL (`tacxcngpqwlwncqwyjhh`) or any API key matching the `groq-api-key`, `anthropic-api-key`, `supabase-service-role`, or `hardcoded-db-password` rules already defined in `.gitleaks.toml`.

---

**Section 3 — HIGH: Open-Range Dependencies SHALL Be Pinned**

3.1 WHEN `requirements.txt` is installed THEN the system SHALL install `cachetools==5.5.0` (or the latest tested version, pinned exactly), `opentelemetry-api==1.27.0`, and `opentelemetry-sdk==1.27.0` (or the latest tested versions, pinned exactly) with no open ranges (`>=`) present in the file.

3.2 WHEN a supply-chain attacker publishes a new malicious version of any dependency THEN the system SHALL NOT automatically install it because all versions are exact-pinned and `pip install` will fail if the hash does not match.

---

**Section 4 — HIGH: Deploy Workflow SHALL Run Database Migrations**

4.1 WHEN the `deploy.yml` workflow deploys to GKE THEN the system SHALL run `alembic upgrade head` as a Kubernetes Job (or pre-deploy step) BEFORE rolling out the new application pods, so the schema is always at the version the new code expects.

4.2 WHEN the Alembic migration job fails THEN the system SHALL halt the deployment and NOT proceed to rolling out new application pods.

---

**Section 5 — HIGH: BYOK Free Quota Increment SHALL Be Atomic with Request Completion**

5.1 WHEN a Free plan BYOK user completes a successful LLM request THEN the system SHALL automatically and atomically increment the BYOK counter via `increment_byok_free_counter()` without requiring the route handler to remember to call it.

5.2 WHEN `enforce_plan()` returns `allowed=True` for a BYOK Free user THEN the system SHALL provide a mechanism (e.g., a returned callable or middleware hook) that guarantees the counter is incremented exactly once after the request succeeds, even if the handler raises an exception.

---

**Section 6 — MEDIUM: `seed_plans.py` SHALL Be Schema-Complete**

6.1 WHEN `scripts/seed_plans.py` is run THEN the system SHALL seed all 6 plans with prices matching `plan_config.py` exactly: Free=₹0, Starter=₹99, Pro=₹599, Team=₹1,999, Business=₹4,999, Enterprise=₹9,999.

6.2 WHEN the seed script is run against an already-seeded database THEN the system SHALL UPDATE existing rows rather than failing silently or creating duplicates.

---

**Section 7 — MEDIUM: Dual GCP Auth Conditions SHALL Be Mutually Exclusive**

7.1 WHEN both `WIF_PROVIDER` and `GCP_SA_KEY` GitHub Secrets are set THEN the system SHALL prefer WIF (Workload Identity Federation) and SHALL NOT fall back to SA key in the same run, using `if/else` conditional steps instead of two independent `if` conditions.

---

**Section 8 — MEDIUM: Staging Startup Validation SHALL Accept Test Payment Keys**

8.1 WHEN `validate_startup_secrets()` runs in `staging` environment THEN the system SHALL accept Razorpay test keys (`rzp_test_`) and Stripe test keys (`sk_test_`) without blocking startup, reserving the live-key requirement for `production` / `prod` environments only.

---

### Unchanged Behavior (Regression Prevention)

3.1 WHEN the application starts in `production` or `prod` environment with `SECRET_KEY` set to a placeholder value THEN the system SHALL CONTINUE TO block startup via `validate_startup_secrets()` raising a `RuntimeError`.

3.2 WHEN a Supabase JWT is presented with an unknown `kid` THEN the system SHALL CONTINUE TO force-refresh JWKS once (with a 30-second cooldown to prevent DoS) and reject the token if `kid` is still not found after refresh.

3.3 WHEN `enforce_plan()` is called for a Free plan BYOK user who has reached the 50 req/month cap THEN the system SHALL CONTINUE TO return `allowed=False` with `block_reason="byok_free_monthly_limit_exceeded"`.

3.4 WHEN `enforce_plan()` is called for a non-BYOK Free plan user who has exceeded `$0.01/month` in managed AI cost THEN the system SHALL CONTINUE TO return `allowed=False` with `block_reason="managed_cost_ceiling_exceeded"`.

3.5 WHEN paid plan users (Starter, Pro, Team, Business, Enterprise) make requests within their quota THEN the system SHALL CONTINUE TO route them according to their plan's `PLAN_ROUTING_MIX` without any quota block.

3.6 WHEN the CI backend test suite runs THEN the system SHALL CONTINUE TO pass all tests in `tests/test_auth/`, `tests/billing/`, `tests/routing/`, `tests/payments/`, `tests/observability/`, `tests/abuse/`, `tests/chaos/`, `tests/deployment/`, `tests/security/`, and `tests/red_team/`.

3.7 WHEN `scripts/seed_plans.py` is re-run against an already-seeded database THEN the system SHALL CONTINUE TO update existing plan rows without creating duplicate records, using the `SELECT → UPDATE if exists / INSERT if not exists` pattern already implemented.

3.8 WHEN the CORS middleware receives a request from an origin not in `ALLOWED_ORIGINS` THEN the system SHALL CONTINUE TO reject it with a CORS error when `STRICT_CORS=true`.

3.9 WHEN the database connection pool is configured for Supabase Supavisor THEN the system SHALL CONTINUE TO use `statement_cache_size=0` in asyncpg connect args to prevent `DuplicatePreparedStatementError` in transaction-pool mode.

3.10 WHEN `deploy.yml` deploys to GKE using Workload Identity Federation THEN the system SHALL CONTINUE TO authenticate via WIF (the preferred, keyless method) rather than a static service account JSON key.

3.11 WHEN any route handler calls `enforce_plan(using_byok=True)` and the BYOK cap check passes THEN the system SHALL CONTINUE TO return `byok_remaining` as part of the `PlanContext` so callers can surface quota information to the user.

3.12 WHEN the `Dockerfile` builds the production image THEN the system SHALL CONTINUE TO run as a non-root `appuser` and use `gunicorn` with `UvicornWorker`, `--max-requests 2000`, and `--graceful-timeout 30`.

---

## Bug Condition Derivation

### Issue 1 — Production Secrets Exposure (CRITICAL)

```pascal
FUNCTION isBugCondition_SecretsExposed(F)
  INPUT: F of type File (path in repository)
  OUTPUT: boolean

  RETURN F.path == ".env.production"
         AND F.contains_regex("gsk_[a-zA-Z0-9]{52}")        // real Groq key
         OR  F.contains_regex("sk-ant-api03-[a-zA-Z0-9\-_]+") // real Anthropic key
         OR  F.contains_regex("sk-proj-[a-zA-Z0-9\-_]+")     // real OpenAI key
         OR  F.contains_regex("postgresql://[^:]+:[^@]{8,}@") // real DB password
         OR  F.contains_regex("rediss://[^@]+@[a-z].*upstash") // real Redis password
END FUNCTION

// Property: Fix Checking
FOR ALL F WHERE isBugCondition_SecretsExposed(F) DO
  content ← read(F')
  ASSERT NOT contains_real_credentials(content)
  ASSERT all_values_are_placeholders(content)
END FOR

// Property: Preservation Checking
FOR ALL F WHERE NOT isBugCondition_SecretsExposed(F) DO
  ASSERT F(X) = F'(X)  // no other files changed
END FOR
```

### Issue 2 — Open-Range Dependencies

```pascal
FUNCTION isBugCondition_OpenRange(dep)
  INPUT: dep of type Dependency (name, version_spec)
  OUTPUT: boolean

  RETURN dep.version_spec MATCHES ">=|>|~=" AND dep.name IN requirements.txt
END FUNCTION

FOR ALL dep WHERE isBugCondition_OpenRange(dep) DO
  spec ← get_version_spec(dep, requirements_fixed.txt)
  ASSERT spec MATCHES "==" AND NOT MATCHES ">="
END FOR
```

### Issue 3 — Missing Alembic Migration in Deploy

```pascal
FUNCTION isBugCondition_MissingMigration(workflow_run)
  INPUT: workflow_run of type GKEDeployRun
  OUTPUT: boolean

  RETURN workflow_run.steps NOT_CONTAINS "alembic upgrade head"
         AND workflow_run.triggered_by IN ("push:main", "tag:v*")
END FUNCTION

FOR ALL run WHERE isBugCondition_MissingMigration(run) DO
  steps ← get_steps(run')
  ASSERT EXISTS step IN steps WHERE step.command == "alembic upgrade head"
  ASSERT step.runs_before(pod_rollout_step)
END FOR
```

### Issue 4 — BYOK Counter Not Guaranteed

```pascal
FUNCTION isBugCondition_ByokCounterRace(ctx)
  INPUT: ctx of type PlanContext
  OUTPUT: boolean

  RETURN ctx.plan_code == "free"
         AND ctx.using_byok == true
         AND ctx.allowed == true
         AND counter_increment_called == false
END FUNCTION

FOR ALL ctx WHERE isBugCondition_ByokCounterRace(ctx) DO
  counter_before ← get_byok_counter(ctx.user_id)
  execute_request(ctx)
  counter_after ← get_byok_counter(ctx.user_id)
  ASSERT counter_after == counter_before + 1
END FOR
```
