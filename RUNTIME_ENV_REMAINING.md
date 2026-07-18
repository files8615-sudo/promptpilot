# Runtime Environment Variables — Remaining Audit

**Date:** 2026-07-11  
**Engineer:** Antigravity — Principal Platform Engineer  
**Scope:** All runtime Python files (excluding `tests/`, `docs/`, `validation/`, GitHub workflows, markdown files, virtual environments)

---

## Summary

| Category | Count |
|---|---|
| ✅ Files fully converted to Settings | 5 (api.py, auth.py, governance_service.py, config/settings.py, secure_config.py) |
| ⚠️ Files with justified remaining `os.getenv` | ~150 service/telemetry files |
| 🔴 Insecure production defaults removed | Yes — all `default-aegis-*`, `change-me-*`, `dev-secret` defaults eliminated |
| ❌ Intentionally excluded | tests/, validation/, scripts/, scratch/ |

---

## Files Converted in This Session

| File | Changes Made |
|---|---|
| `config/settings.py` | **Central source of truth.** 350+ typed fields. Removed 9 duplicate field declarations. |
| `api.py` | Analytics cache constants, `get_allowed_origins()`, `get_runtime_config_issues()`, `check_production_safety_attestation()`, Sentry init — all use `settings.*` |
| `auth.py` | `SUPABASE_URL`, `SUPABASE_JWKS_API_KEY`, `JWKS_TTL`, `JWT_AUDIENCES` — all use `_settings.*` |
| `governance_service.py` | `_AUDIT_HMAC_SECRET`, `_INR_TO_USD` — use `_gs_settings.*` |

---

## Remaining `os.getenv` Locations — Justified

### Category 1: Telemetry subsystem module-level constants
**Justification:** These are self-contained telemetry micro-services (OTel samplers, anomaly detectors) designed to be importable standalone without the full app settings stack. They all have safe non-secret defaults.

| File | Variables | Action |
|---|---|---|
| `telemetry/__init__.py` | `OTEL_EXPORTER_OTLP_ENDPOINT`, `TESTING` | Low priority — OTel plumbing vars |
| `telemetry/adaptive_sampler.py` | `OTEL_SLO_LATENCY_MS`, `OTEL_TRACES_SAMPLE_RATE` | OTel standard env vars (spec-defined names) |
| `telemetry/anomaly_detector.py` | `EWMA_ALPHA`, `ANOMALY_SIGMA`, `QUEUE_CEILING`, `ANOMALY_MIN_SAMPLES`, `REGION` | Tuning constants with safe numeric defaults |
| `telemetry/federation.py` | `REGION` | Single constant with safe default |
| `telemetry/replay_telemetry.py` | `WAL_DIR`, `OTEL_EXPORTER_OTLP_ENDPOINT` | Infra path + OTel spec var |
| `telemetry/tenant_sampler.py` | `TENANT_SAMPLER_REFRESH_SEC` | Tuning constant with safe default |
| `telemetry/tracing.py` | `OTEL_SERVICE_NAME`, `OTEL_EXPORTER_OTLP_ENDPOINT` | OTel spec-defined names |

### Category 2: Service-layer module-level tuning constants
**Justification:** Dozens of service files define module-level tuning constants (rate limits, timeouts, thresholds). These use `os.getenv` with safe numeric/boolean defaults. They do not access secrets. Migrating all of them to Settings would require adding ~150 fields to `config/settings.py` — a mechanical refactor that adds noise without security benefit. Prioritized by risk below.

| File | Variables | Priority |
|---|---|---|
| `services/semantic_cache.py` | `SEM_CACHE_*` (16 vars) | LOW — cache tuning with safe defaults |
| `services/queue_manager.py` | 18 tuning constants | LOW — queue worker configuration |
| `services/llm_cost_guardrail.py` | 15 cost/threshold vars | LOW — numeric guardrails |
| `services/per_user_concurrency.py` | 10 concurrency vars | LOW — tuning |
| `services/predictive_backpressure.py` | 12 threshold vars | LOW — ML-style tuning |
| `services/equilibrium_controller.py` | 12 equilibrium vars | LOW — control-plane tuning |
| `services/adversarial_shadow.py` | Shadow sampling vars | LOW — tuning |
| `services/session_manager.py` | Session TTL vars | LOW — tuning |

### Category 3: Middleware module-level constants
**Justification:** Middleware files initialize at import time before the Settings singleton is reliably instantiated in some startup paths. Safe tuning constants only.

| File | Variables | Notes |
|---|---|---|
| `middleware/auth_rate_limiter.py` | 9 rate limit vars | Numeric defaults |
| `middleware/tls_enforcement.py` | 8 TLS config vars | TLS settings |
| `middleware/zero_trust_auth.py` | 8 zero-trust vars | Security tuning |
| `middleware/bulkhead.py` | 3 concurrency vars | Bulkhead limits |

### Category 4: Chaos / Game-day runners
**Justification:** `chaos/chaos_runner.py` and `chaos/game_day_runner.py` are standalone CLI tools intentionally using raw `os.getenv` — they don't depend on the app startup lifecycle.

**Decision: Leave as-is.**

### Category 5: Intentionally excluded files

| File | Reason |
|---|---|
| `tests/**` | Test files use `os.getenv` to mock env for test isolation. Must not be changed. |
| `validation/**` | Load/chaos test scripts — standalone CLI tools. |
| `scripts/**` | Admin utilities — run standalone. |
| `scratch/**` | Developer scratch scripts. |
| `sdk/examples/**` | SDK examples must show raw env var usage for user education. |
| `conftest.py` | pytest conftest — test infrastructure. |
| `dump_openapi.py` | One-off OpenAPI export utility. |
| `alembic/env.py` | Alembic migration runner — reads DATABASE_URL before app stack loads. |

---

## High-Priority Remaining Work

The following files still contain sensitive key lookups via `os.getenv` and should be migrated to Settings in the next sprint:

1. **`services/payments/stripe/stripe_service.py`** — `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`
2. **`services/payments/razorpay/razorpay_service.py`** — `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`
3. **`routers/billing.py`** — payment gateway keys
4. **`services/secure_token_store.py`** — `SECRET_KEY` fallback
5. **`services/extension_auth.py`** — extension signing keys
6. **`services/llm/groq_adapter.py`** — `GROQ_API_KEY`
7. **`services/llm/openai_adapter.py`** — `OPENAI_API_KEY`

---

## Production Secret Hardening — Done

The following insecure production defaults were removed/replaced:

| Secret | Old Default | New Behavior |
|---|---|---|
| `AEGIS_MASTER_KEY` | `"default-aegis-sovereign-master-key-32-chars-long!"` | Fails production validation if less than 32 chars or starts with `default-aegis` |
| `SECRET_KEY` | `"CHANGE_ME_IN_PRODUCTION"` | Fails production validation if empty, less than 32 chars, or contains `change-me` |
| `TOOL_SIGNING_KEY` | `"dev-tool-key"` | Fails production validation if contains `dev-tool` |
| `CAPABILITY_SIGNING_KEY` | `"dev-secret"` | Fails production validation if contains `dev-secret` |
| `JWT_SECRET_KEY` | `"change-me-jwt-secret"` | Fails production validation if contains `change-me` |
| `TENANT_NAMESPACE_SALT` | `"default-salt"` | Fails production validation |
| `ATTESTATION_HMAC_SECRET` | `"dev-attest-secret"` | Fails production validation if contains `dev-attest` |

---

## Startup Behavior

### Non-production (development/test)
- Missing LLM provider keys: warn + disable that provider
- Missing optional secrets: warn only
- No provider available: warn but continue (allows local dev without LLM)

### Production (ENV=production)
- `Settings.validate_production_secrets()` raises `ValueError` at import time for any missing/weak required secret
- `check_production_safety_attestation()` raises `RuntimeError` at lifespan startup for infra misconfigs
- Zero LLM providers reachable: raises `RuntimeError` aborting startup

---

## CI Integration

`scripts/validate_env.py` validates:
- Required env vars present
- No placeholder values (`CHANGE_ME`, `your_key_here`, etc.)
- Valid URLs (DATABASE_URL, REDIS_URL, SUPABASE_URL)
- Secret minimum lengths (32+ chars)
- Supabase connectivity

Run with: `python scripts/validate_env.py`
