# Implementation Plan: Deployment Readiness Audit — Bug Fixes

## Overview

Eight issues were identified blocking or risking production deployment. Tasks are ordered by severity (CRITICAL → HIGH → MEDIUM → LOW). Each task targets a specific file or code path with concrete changes. No new dependencies are introduced.

---

## Tasks

- [x] 1. [CRITICAL] Sanitize `.env.production` and `frontend/.env.production`
  - [x] 1.1 Replace all real secrets in `.env.production` with `.env.example`-style placeholders
    - Replace `DATABASE_URL` and `DATABASE_READONLY_URL` with `postgresql://postgres.YOUR_PROJECT_REF:REPLACE_WITH_VAULT_SECRET@aws-0-REGION.pooler.supabase.com:6543/postgres`
    - Replace `SECRET_KEY` and `AUDIT_LOG_HMAC_SECRET` with `REPLACE_WITH_VAULT_SECRET` (32-char minimum)
    - Replace `SUPABASE_URL` with `https://YOUR_PROJECT_REF.supabase.co`
    - Replace `SUPABASE_ANON_KEY` and `SUPABASE_JWKS_API_KEY` with `REPLACE_WITH_VAULT_SECRET`
    - Replace `SUPABASE_JWT_SECRET` with `REPLACE_WITH_VAULT_SECRET`
    - Replace the Upstash Redis URL in `REDIS_URL`, `REDIS_CACHE_URL`, `REDIS_QUEUE_URL` with `rediss://default:REPLACE_WITH_VAULT_SECRET@YOUR_REDIS_HOST:6379`
    - Replace `GROQ_API_KEY` (`gsk_…`), `OPENAI_API_KEY` (`sk-proj-…`), `ANTHROPIC_API_KEY` (`sk-ant-…`), and `GEMINI_API_KEY` with `REPLACE_WITH_VAULT_SECRET`
    - Replace the real `SENTRY_DSN` value with `https://REPLACE_WITH_SENTRY_KEY@sentry.io/REPLACE_WITH_PROJECT_ID`
    - Keep all non-secret configuration (model names, timeouts, feature flags, pricing overrides) unchanged
    - Add or verify the header comment: `# ⚠️ All real secrets must be injected at runtime via Vault / External Secrets Operator.`
    - _Requirements: Issue 1 (bugfix.md §1.1, §1.2, Expected §2.1, §2.2)_
  - [x] 1.2 Sanitize `frontend/.env.production`
    - Replace `VITE_SUPABASE_URL` value `https://tacxcngpqwlwncqwyjhh.supabase.co` with `https://YOUR_PROJECT_REF.supabase.co`
    - Replace `VITE_SUPABASE_ANON_KEY` JWT value with `REPLACE_WITH_CI_SECRET`
    - Add a comment: `# Real values are injected at CI build time via GitHub Secrets (VITE_SUPABASE_URL, VITE_SUPABASE_ANON_KEY)`
    - Leave `VITE_API_BASE_URL`, `VITE_WS_BASE_URL`, and `VITE_SENTRY_DSN` unchanged (non-identifying public values)
    - _Requirements: Issue 1 (bugfix.md §1.3, Expected §2.3)_

- [x] 2. Checkpoint — verify no real secrets remain
  - Run `grep -rn "tacxcngpqwlwncqwyjhh\|gsk_\|sk-ant-\|sk-proj-\|SAaThE3W8\|upstash.io" .env.production frontend/.env.production` and confirm zero matches before proceeding.

- [x] 3. [HIGH] Pin open-range dependencies in `requirements.txt`
  - [x] 3.1 Pin `cachetools` to an exact version
    - Change `cachetools>=5.3.0` to `cachetools==5.5.0` (latest stable as of audit date)
    - _Requirements: Issue 2 (bugfix.md §2.1, §2.2, Expected §3.1)_
  - [x] 3.2 Pin OpenTelemetry packages to exact versions
    - Change `opentelemetry-api>=1.24.0` to `opentelemetry-api==1.27.0`
    - Change `opentelemetry-sdk>=1.24.0` to `opentelemetry-sdk==1.27.0`
    - Confirm no other `>=` or `~=` version specifiers remain in `requirements.txt` (the file comment already documents the no-open-ranges policy)
    - _Requirements: Issue 2 (bugfix.md §2.1, §2.2, Expected §3.1, §3.2)_

- [x] 4. [HIGH] Add Alembic migration step to `deploy.yml`
  - [x] 4.1 Add a `migrate` job to `.github/workflows/deploy.yml` that runs before `deploy`
    - Insert a new job `migrate` between `build` and `deploy` in the YAML
    - The job needs `build` in its `needs` list and should run only on `main` branch or version tags (same `if` condition as `build`)
    - Add `permissions: contents: read` and `id-token: write` (WIF needed to talk to GKE)
    - Authenticate to GCP using the same WIF/key `if/else` pattern as the `build` job (see Issue 6 fix below — apply the fixed mutually-exclusive auth pattern here)
    - Get GKE credentials via `google-github-actions/get-gke-credentials@v2` with `cluster_name` and `location` from env vars
    - Run the migration as a Kubernetes Job:
      ```yaml
      - name: Run Alembic migrations
        run: |
          kubectl create job alembic-migrate-${{ needs.build.outputs.image_tag }} \
            --image=${{ env.REGISTRY }}/api:${{ needs.build.outputs.image_tag }} \
            --namespace=prompt-intel \
            -- alembic upgrade head
          kubectl wait job/alembic-migrate-${{ needs.build.outputs.image_tag }} \
            --for=condition=complete \
            --timeout=120s \
            --namespace=prompt-intel
      ```
    - Add `--timeout=120s` and fail the job if the migration job fails (no `continue-on-error`)
  - [x] 4.2 Update the `deploy` job's `needs` list to include `migrate`
    - Change `needs: build` to `needs: [build, migrate]` in the `deploy` job
    - This guarantees that pod rollout is blocked if migrations fail
    - _Requirements: Issue 3 (bugfix.md §3.1, §3.2, Expected §4.1, §4.2)_

- [x] 5. [HIGH] Make BYOK free-quota counter increment atomic/guaranteed
  - [x] 5.1 Wrap the BYOK counter increment in a FastAPI middleware or dependency that fires after a successful response
    - Open `services/plan_enforcement.py`
    - Review `enforce_plan()`: confirm that it does NOT call `increment_byok_free_counter()` internally for `allowed=True` BYOK Free cases
    - Create (or extend) a FastAPI background task or response hook in the middleware layer that calls `increment_byok_free_counter(user_id)` after every response where `request.state.plan_ctx` is set, `plan_ctx.plan_code == "free"`, `plan_ctx.using_byok == True`, and the HTTP response status code is `< 400`
    - The preferred approach is a FastAPI `BackgroundTask` attached to the response in the middleware — this runs after the response is sent but before the connection closes, ensuring the counter increments even if the route handler never explicitly calls it
    - Alternatively, call `increment_byok_free_counter()` unconditionally inside `enforce_plan()` immediately before returning `allowed=True` for BYOK Free users, wrapped in a `try/except` that logs but does not swallow the main flow
    - Ensure the chosen approach does NOT break the regression behavior: `enforce_plan()` must still return `byok_remaining` in `PlanContext` (Unchanged Behavior §3.11)
    - _Requirements: Issue 4 (bugfix.md §4.1, §4.2, Expected §5.1, §5.2)_
  - [ ]* 5.2 Write a unit test confirming counter is incremented even when handler raises after enforce_plan
    - Test scenario: mock a route that calls `enforce_plan(using_byok=True)` for a Free user, then raises an exception after `enforce_plan` returns
    - Assert that `increment_byok_free_counter` was still called exactly once
    - _Requirements: Issue 4 (bugfix.md §4.2, Unchanged Behavior §3.3)_

- [x] 6. Checkpoint — run existing BYOK tests
  - Run `pytest tests/billing/test_byok_free_limit.py tests/test_gap_fixes.py -x --tb=short -q` and confirm all pass before proceeding.

- [x] 7. [MEDIUM] Complete `seed_plans.py` schema with missing enforcement fields
  - [x] 7.1 Add missing enforcement columns to all plan rows in `scripts/seed_plans.py`
    - Add `managed_cost_ceiling_usd` to each plan dict, sourced from `plan_config.py` `PlanLimits.managed_cost_ceiling_usd` values
    - Add `rate_limit_per_minute` to each plan dict, sourced from `plan_config.py` `PlanLimits.rate_limit_per_minute`
    - Add `byok_request_cap` to each plan dict (Free=50, others=None or the config value)
    - Ensure the `Plan` SQLAlchemy model in `database/models.py` has columns for these three fields; if the columns are missing, add them with appropriate types (`Numeric(10,4)` for USD, `Integer` for the others, all nullable for backward compatibility)
    - If columns are added to the model, create a new Alembic migration: `alembic revision --autogenerate -m "add_enforcement_fields_to_plans"`
    - The existing upsert pattern (SELECT → update if exists / insert if not exists) must be preserved — only extend the `p_data` dict and the `setattr` loop
    - _Requirements: Issue 5 (bugfix.md §5.1, §5.2, Expected §6.1, §6.2, Unchanged Behavior §3.7)_

- [x] 8. [MEDIUM] Fix dual GCP auth in `deploy.yml` — make WIF and SA key mutually exclusive
  - [x] 8.1 Convert the two independent `if` auth steps to an `if/else` pattern in all three jobs that authenticate to GCP (`build`, `deploy`, `terraform-plan`)
    - For each job, the WIF auth step keeps `if: ${{ secrets.WIF_PROVIDER != '' }}`
    - The SA key fallback step changes its condition to `if: ${{ secrets.WIF_PROVIDER == '' && secrets.GCP_SA_KEY != '' }}` (only runs when WIF is NOT configured)
    - This prevents both auth mechanisms from running simultaneously when both secrets are present
    - _Requirements: Issue 6 (bugfix.md §6.2, Expected §7.1, Unchanged Behavior §3.10)_
  - [x] 8.2 Scope `gcloud auth configure-docker` to `gcr.io` only in the `build` job
    - Change `run: gcloud auth configure-docker` to `run: gcloud auth configure-docker gcr.io`
    - This limits credential scope to the project's GCR registry rather than all GCR registries globally
    - _Requirements: Issue 6 (bugfix.md §6.1)_

- [x] 9. [MEDIUM] Fix staging startup validation to accept test payment keys
  - [x] 9.1 Update `validate_startup_secrets()` in `secure_config.py` to allow test keys in staging
    - Locate the Razorpay key check (currently: `if env in ("production", "prod", "staging") and not razorpay_key.startswith("rzp_live_")`)
    - Change the environment guard to `if env in ("production", "prod")` only, removing `"staging"` from the tuple
    - For staging, add a separate check that accepts either `rzp_live_` OR `rzp_test_` prefixes, and raises only if neither pattern matches (i.e., it is a blank placeholder like `REPLACE_WITH_SECRET_FROM_VAULT`)
    - Apply the identical narrowing to the Stripe check: change `if env in ("production", "prod", "staging") and stripe_key.startswith("sk_test_")` to `if env in ("production", "prod") and stripe_key.startswith("sk_test_")`
    - For staging Stripe, accept `sk_test_` or `sk_live_` and raise only for blank/placeholder values
    - Ensure the production `rzp_live_` / `sk_live_` requirement is **not relaxed** — the regression test in `tests/test_sentry_config.py` and Unchanged Behavior §3.1 must continue to pass
    - _Requirements: Issue 7 (bugfix.md §8.1, §8.2, Expected §8.1)_
  - [ ]* 9.2 Write or update unit tests for the staging key validation change
    - Add test: staging env with `RAZORPAY_KEY_ID=rzp_test_xxx` should NOT raise
    - Add test: staging env with `STRIPE_SECRET_KEY=sk_test_xxx` should NOT raise
    - Add test: staging env with `RAZORPAY_KEY_ID=REPLACE_WITH_SECRET_FROM_VAULT` SHOULD raise
    - Add test: production env with `RAZORPAY_KEY_ID=rzp_test_xxx` SHOULD raise (regression guard)
    - _Requirements: Issue 7 (bugfix.md §8.1, §8.2, Unchanged Behavior §3.1)_

- [x] 10. [LOW] Update Gitleaks CI scan to cover full repository history
  - [x] 10.1 Ensure the `secret-detection` job in `.github/workflows/security.yml` scans the full repo
    - Verify `actions/checkout@v4` in the `secret-detection` job already has `fetch-depth: 0` — it does. No change needed here.
    - The `gitleaks/gitleaks-action@v2` by default scans only the PR diff. Add an explicit `args` input to force a full `detect` scan:
      ```yaml
      with:
        config-path: .gitleaks.toml
        report-format: sarif
        report-path: results.sarif
        args: --no-git  # scan working tree, not just diff
      ```
    - Alternatively, if `--no-git` is too broad (scans node_modules, .venv), use `args: --log-opts="--all"` to scan all branches and all commits, not just the current PR diff
    - The `.gitleaks.toml` `allowlist.paths` already excludes `.venv`, `node_modules`, lock files, and `.db` files — these exclusions remain in effect regardless of scan mode
    - Add the real Supabase project reference as an additional custom rule or allowlist entry if needed to avoid false-positive suppression on the now-sanitized placeholder files
    - _Requirements: Issue 8 (bugfix.md §1.4, Expected §2.4)_

- [x] 11. Final checkpoint — full test suite
  - Run `pytest tests/ -x --tb=short -q` (with `DATABASE_URL` and `REDIS_URL` set) and confirm all existing tests pass.
  - Verify no `>=` version specifiers remain: `grep ">=" requirements.txt` should return empty.
  - Verify no real credentials remain in env files: `grep -rn "tacxcngpqwlwncqwyjhh\|gsk_Z\|sk-ant-api\|sk-proj-b" .env.production frontend/.env.production` should return empty.

---

## Notes

- Tasks marked with `*` are optional test sub-tasks and can be skipped for a faster fix pass, but are strongly recommended given the billing and security scope.
- Issues 1 (secrets sanitization) and 6 (Gitleaks scan) are tightly coupled — sanitize first, then confirm the scanner can detect the original patterns against history.
- The Alembic migration job (Task 4) must be added to the `migrate` job before updating `deploy`'s `needs` list to avoid a broken pipeline.
- After completing Task 7, run `alembic upgrade head` locally against a test database to confirm the generated migration applies cleanly before pushing.
- After all fixes are applied, all exposed credentials listed in bugfix.md §1.1 must be rotated externally: regenerate Supabase project credentials, revoke and reissue all LLM API keys, rotate the Redis password, and regenerate `SECRET_KEY` / `AUDIT_LOG_HMAC_SECRET` in the secrets store.

## Task Dependency Graph

```json
{
  "waves": [
    { "wave": 1, "tasks": ["1"] },
    { "wave": 2, "tasks": ["2"] },
    { "wave": 3, "tasks": ["3", "4", "5"] },
    { "wave": 4, "tasks": ["6"] },
    { "wave": 5, "tasks": ["7", "8", "9", "10"] },
    { "wave": 6, "tasks": ["11"] }
  ]
}
```

- Task 2 depends on Task 1 — must sanitize before verifying.
- Tasks 3, 4, and 5 can run in parallel after Task 2.
- Task 4.2 (update `deploy` job `needs`) depends on Task 4.1 (create `migrate` job).
- Task 6 depends on Task 5 — run BYOK tests after counter fix.
- Tasks 7–10 can run in parallel after Task 6.
- Task 11 depends on all preceding tasks.
