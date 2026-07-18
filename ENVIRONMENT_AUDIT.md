# Environment Audit Report

**Date:** 2026-07-11  
**Auditor:** Principal Platform Engineer (Automated Audit)  
**Scope:** Full runtime environment variable scan — `api.py`, `services/`, `workers/`, `middleware/`, `auth/`, `telemetry/`, `observability/`, `config/`, `model_gateway.py`

---

## Summary of Changes

| Category | Before | After |
|---|---|---|
| Variables in `.env.example` | ~25 | 60+ |
| LLM providers with health ping | 4 (OpenAI, Anthropic, Gemini, Groq) | 4 (OpenAI, Anthropic, Gemini, Groq) |
| Crash behavior on missing all providers | Silent (CRITICAL log only) | `RuntimeError` at startup |
| Crash behavior on single missing provider | Silent | Warn + disable (no change to behavior) |
| Startup configuration banner | None | Structured banner on every boot |
| Standalone validation script | None | `scripts/validate_env.py` |
| Docker Compose env contract | Implicit (env_file only) | Explicit `environment:` block with required/optional |
| `.env.docker` provider coverage | OpenAI + Groq only | OpenAI, Anthropic, Gemini, Groq documented |

---

## Files Modified

| File | Change |
|---|---|
| [`.env.example`](.env.example) | Complete rewrite — 60+ vars grouped by category, single source of truth |
| [`services/provider_health_check.py`](services/provider_health_check.py) | Refactored health checks for 4 active providers (removed MiniMax and GLM) |
| [`api.py`](api.py) | Crash-if-no-provider guard + startup configuration banner |
| [`docker-compose.yml`](docker-compose.yml) | Explicit `environment:` block for all provider/security keys |
| [`.env.docker`](.env.docker) | Added Anthropic, Gemini, security secrets, observability, feature flags |
| [`model_gateway.py`](model_gateway.py) | Removed unused MiniMax/GLM imports and startup crash check |

## Files Created

| File | Purpose |
|---|---|
| [`scripts/validate_env.py`](scripts/validate_env.py) | Standalone pre-deploy env validation (exit 0/1) |
| [`ENVIRONMENT_AUDIT.md`](ENVIRONMENT_AUDIT.md) | This document |

---

## Runtime Variable Inventory

### LLM Providers

| Variable | Required | Default | Source File(s) |
|---|---|---|---|
| `OPENAI_API_KEY` | ⚠ At least one provider | — | `services/model_gateway.py`, `llm_service.py` |
| `OPENAI_MODEL` | No | `gpt-4o` | `services/model_gateway.py` |
| `OPENAI_CONCURRENCY` | No | `8` | `services/model_gateway.py` |
| `ANTHROPIC_API_KEY` | ⚠ At least one | — | `services/model_gateway.py`, `llm_service.py` |
| `ANTHROPIC_MODEL` | No | `claude-3-5-sonnet-20241022` | `services/model_gateway.py`, `llm_service.py` |
| `CLAUDE_CONCURRENCY` | No | `6` | `services/model_gateway.py` |
| `GEMINI_API_KEY` | ⚠ At least one | — | `services/model_gateway.py`, `llm_service.py` |
| `GEMINI_MODEL` | No | `gemini-1.5-flash` | `services/model_gateway.py`, `llm_service.py` |
| `GEMINI_CONCURRENCY` | No | `6` | `services/model_gateway.py` |
| `GROQ_API_KEY` | ⚠ At least one | — | `services/model_gateway.py`, `llm_service.py` |
| `GROQ_MODEL` | No | `llama-3.3-70b-versatile` | `services/model_gateway.py` |
| `GROQ_CONCURRENCY` | No | `16` | `services/model_gateway.py` |
| `OLLAMA_BASE_URL` | No | `""` | `llm_service.py` |

### Database

| Variable | Required | Source File(s) |
|---|---|---|
| `DATABASE_URL` | ✅ Yes | `api.py`, `alembic/env.py` |
| `DATABASE_READONLY_URL` | No | `api.py` |
| `POSTGRES_USER` | Docker only | `docker-compose.yml` |
| `POSTGRES_PASSWORD` | Docker only | `docker-compose.yml` |
| `ALEMBIC_DB_URL` | No | `alembic/env.py` |
| `CLOUD_SQL_PRIVATE_IP` | No (Vault mode) | `secure_config.py` |
| `DB_POOL_SIZE` | No | `config/settings.py` |
| `DB_MAX_OVERFLOW` | No | `config/settings.py` |
| `DB_POOL_TIMEOUT_SECONDS` | No | `config/settings.py` |
| `DB_POOL_RECYCLE_SECONDS` | No | `config/settings.py` |

### Redis

| Variable | Required | Source File(s) |
|---|---|---|
| `REDIS_URL` | ✅ Yes | `api.py`, multiple services |
| `REDIS_QUEUE_URL` | No | `api.py` |
| `REDIS_CACHE_URL` | No | `api.py` |
| `REDIS_PASSWORD` | Production | `docker-compose.yml` |
| `REDIS_MAX_CONNECTIONS` | No | `api.py` |
| `CELERY_BROKER_URL` | Workers | `workers/` |
| `CELERY_RESULT_BACKEND` | Workers | `workers/` |

### Security

| Variable | Required | Source File(s) |
|---|---|---|
| `SECRET_KEY` | ✅ Yes (≥32 chars) | `api.py`, `config/settings.py` |
| `AUDIT_LOG_HMAC_SECRET` | ✅ Yes (≠ SECRET_KEY) | `secure_config.py` |
| `CAPABILITY_BROKER_SECRET` | ✅ Yes | `services/zero_trust/capability_broker.py` |
| `SEM_CACHE_HMAC_SECRET` | ✅ Yes | `services/semantic_cache.py` |
| `REQUEST_SIGNING_SECRET` | ✅ Yes (production) | `middleware/zero_trust_auth.py` |
| `INTERNAL_SERVICE_HMAC_SECRET` | ✅ Yes (workers) | `auth/service_auth.py` |
| `AEGIS_MASTER_KEY` | ✅ Yes (≥32 chars) | `services/tenant_crypto.py` |
| `JWT_PUBLIC_KEY_PEM` | ✅ Yes (production) | `api.py` |
| `ALLOWED_INTERNAL_SERVICES` | No | `auth/service_auth.py` |

### Supabase Auth

| Variable | Required | Source File(s) |
|---|---|---|
| `SUPABASE_URL` | ✅ Yes | `api.py`, `config/settings.py` |
| `SUPABASE_ANON_KEY` | ✅ Yes | `api.py`, `config/settings.py` |
| `SUPABASE_JWT_SECRET` | ✅ Yes | `middleware/zero_trust_auth.py` |
| `SUPABASE_JWKS_API_KEY` | No | `config/settings.py` |
| `SUPABASE_JWKS_CACHE_TTL_SECONDS` | No | `config/settings.py` |
| `JWT_AUDIENCES` | No | `config/settings.py` |
| `LOCAL_TOKEN_AUDIENCE` | No | `config/settings.py` |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | No | `config/settings.py` |

### Payment Providers

| Variable | Required | Source File(s) |
|---|---|---|
| `STRIPE_SECRET_KEY` | No | `api.py` |
| `STRIPE_WEBHOOK_SECRET` | No | `api.py` |
| `STRIPE_WEBHOOK_TOLERANCE_SECONDS` | No | `api.py` |
| `RAZORPAY_KEY_ID` | No | `api.py` |
| `RAZORPAY_KEY_SECRET` | No | `api.py` |
| `RAZORPAY_WEBHOOK_SECRET` | No | `api.py` |

### Observability

| Variable | Required | Source File(s) |
|---|---|---|
| `SENTRY_DSN` | No | `api.py` |
| `SENTRY_TRACES_SAMPLE_RATE` | No | `api.py` |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | No | `telemetry/tracing.py`, `observability/sdk.py` |
| `PROMETHEUS_SCRAPER_CIDR` | No | `api.py` |
| `SLACK_WEBHOOK_URL` | No | `services/drift_protection.py` |
| `SLACK_WEBHOOK_URL_AI` | No | `docker-compose.observability.yml` |
| `SLACK_WEBHOOK_COST` | No | `workers/cost_aggregation_worker.py` |
| `SLACK_WEBHOOK_FINANCE` | No | `workers/daily_financial_jobs.py` |
| `SLACK_WEBHOOK_CHAOS` | No | `chaos/game_day_runner.py` |
| `PAGERDUTY_ROUTING_KEY` | No | `workers/` |

### HashiCorp Vault

| Variable | Required | Default | Source File(s) |
|---|---|---|---|
| `VAULT_ADDR` | No | `""` | `secure_config.py` |
| `VAULT_ROLE` | No | `prompt-api` | `secure_config.py` |
| `VAULT_DB_ROLE` | No | `api-role` | `secure_config.py` |
| `VAULT_KV_PATH` | No | — | `secure_config.py` |
| `VAULT_TOKEN` | No (dev/CI) | — | `secure_config.py` |

### Performance Tuning

| Variable | Default | Source File(s) |
|---|---|---|
| `HTTP_CLIENT_MAX_CONNECTIONS` | `100` | `llm_service.py` |
| `HTTP_CLIENT_MAX_KEEPALIVE` | `20` | `llm_service.py` |
| `GLOBAL_REQUEST_CEILING` | `100` | `services/model_gateway.py` |
| `LLM_GLOBAL_CONCURRENCY` | `20` | `llm_service.py` |
| `MODEL_GATEWAY_MAX_CONNECTIONS` | `100` | `services/model_gateway.py` |
| `LLM_MAX_OUTPUT_TOKENS` | `10000` | `llm_service.py` |
| `LLM_FALLBACK_CACHE_TTL_SECONDS` | `600` | `llm_service.py` |
| `LLM_FALLBACK_CACHE_MAX_ENTRIES` | `256` | `llm_service.py` |
| `HEDGE_RATIO` | `0.10` | `llm_service.py` |
| `HEDGE_TIMEOUT_FACTOR` | `0.70` | `llm_service.py` |
| `PROVIDER_PING_TIMEOUT_SECONDS` | `8.0` | `services/provider_health_check.py` |
| `OPENAI_CONCURRENCY` | `8` | `services/model_gateway.py` |
| `CLAUDE_CONCURRENCY` | `6` | `services/model_gateway.py` |
| `GROQ_CONCURRENCY` | `16` | `services/model_gateway.py` |
| `GEMINI_CONCURRENCY` | `6` | `services/model_gateway.py` |

### Feature Flags & App Config

| Variable | Safe Default | Note |
|---|---|---|
| `ENV` | `development` | Must be `production` on prod |
| `APP_ENV` | `development` | Alias of ENV |
| `APP_VERSION` | `0.0.0` | Set from CI/CD pipeline |
| `DOCKER_ENV` | `false` | Auto-set to `true` in Docker |
| `DEBUG_ENV` | `false` | **Must be `false` in production** |
| `ENABLE_LOADTEST_BYPASS` | `false` | **Must be `false` in production** |
| `ENABLE_PROMPT_ENGINE` | `0` | Set to `1` to enable PIE sub-service |
| `TEST_MODE` | `false` | **Must be `false` in production** |
| `ENABLE_CHAOS` | `false` | **Must be `false` in production** |

---

## Provider Health Check Coverage

| Provider | Key Variable | Availability Check | Health Ping | Error Handling |
|---|---|---|---|---|
| OpenAI | `OPENAI_API_KEY` | ✅ | ✅ `_ping_openai()` — `models.list()` | ✅ 401/429/402 classified |
| Anthropic | `ANTHROPIC_API_KEY` | ✅ | ✅ `_ping_anthropic()` — `count_tokens` | ✅ 401/403/429 classified |
| Gemini | `GEMINI_API_KEY` | ✅ | ✅ `_ping_gemini()` — GET `/models` | ✅ 400/403/429 classified |
| Groq | `GROQ_API_KEY` | ✅ | ✅ `_ping_groq()` — `models.list()` | ✅ 401/429/403 classified |

---

## Startup Validation Rules (validate_env.py)

| Check | Severity | Description |
|---|---|---|
| `DATABASE_URL` present and valid PostgreSQL URL | ERROR | Must be present, not placeholder |
| `REDIS_URL` present and valid Redis URL | ERROR | Must be `redis://` or `rediss://` |
| `SECRET_KEY` ≥ 32 chars, not placeholder | ERROR | Session security |
| `AUDIT_LOG_HMAC_SECRET` ≠ `SECRET_KEY` | ERROR | Key-separation requirement |
| All 7 core secrets unique and ≥ 32 chars | ERROR | Key-separation requirement |
| `SUPABASE_URL` valid HTTPS URL | ERROR | Auth gateway |
| `SUPABASE_ANON_KEY` present | ERROR | Auth gateway |
| `SUPABASE_JWT_SECRET` ≥ 32 chars | ERROR | JWT verification |
| At least one LLM provider key | ERROR | Service cannot start otherwise |
| `JWT_PUBLIC_KEY_PEM` set in production | ERROR | Production safety |
| Individual LLM provider keys missing | WARNING | Provider will be disabled |
| Stripe/Razorpay partial config | WARNING | One key set but webhook secret missing |
| `OTEL_EXPORTER_OTLP_ENDPOINT` not set | INFO | Traces not exported |
| Sentry DSN not set | INFO | Error tracking disabled |

---

## Deployment Readiness Checklist

Before every production deployment, run:

```bash
python scripts/validate_env.py --env-file .env.production.local
```

Expected output: `PASSED: All required environment variables are valid.`

### Required Secrets (must be in Vault or environment before deploy)

- [ ] `SECRET_KEY` — generate: `python -c "import secrets; print(secrets.token_hex(32))"`
- [ ] `AUDIT_LOG_HMAC_SECRET` — **different from SECRET_KEY**
- [ ] `CAPABILITY_BROKER_SECRET`
- [ ] `SEM_CACHE_HMAC_SECRET`
- [ ] `REQUEST_SIGNING_SECRET`
- [ ] `INTERNAL_SERVICE_HMAC_SECRET`
- [ ] `AEGIS_MASTER_KEY`
- [ ] `JWT_PUBLIC_KEY_PEM` — generate: `python scripts/generate_rsa_keys.py`
- [ ] `DATABASE_URL` — Supabase Transaction Mode pooler
- [ ] `REDIS_URL` + `REDIS_PASSWORD`
- [ ] `SUPABASE_URL` + `SUPABASE_ANON_KEY` + `SUPABASE_JWT_SECRET`

### At Least One LLM Provider

- [ ] `OPENAI_API_KEY` **and/or**
- [ ] `ANTHROPIC_API_KEY` **and/or**
- [ ] `GEMINI_API_KEY` **and/or**
- [ ] `GROQ_API_KEY`

### Optional (Recommended for Production)

- [ ] `SENTRY_DSN` — error tracking
- [ ] `OTEL_EXPORTER_OTLP_ENDPOINT` — distributed tracing
- [ ] `SLACK_WEBHOOK_URL` — margin/drift alerts
- [ ] `PAGERDUTY_ROUTING_KEY` — on-call escalation
- [ ] `STRIPE_SECRET_KEY` + `STRIPE_WEBHOOK_SECRET` — payment processing
- [ ] `VAULT_ADDR` + `VAULT_ROLE` — dynamic secret rotation

---

## Remaining Risks

| Risk | Severity | Mitigation |
|---|---|---|
| `api.py` has garbled UTF-8 box-drawing characters in some comment lines | Low | File is functional; cosmetic only. Normalize encoding during next full rewrite. |
| `.env.docker` contains a hardcoded Supabase project ref (`tacxcngpqwlwncqwyjhh`) | Medium | Replaced with `REPLACE_ME` placeholder in this audit. Rotate this value. |
| `services/compliance_engine.py` has a hardcoded fallback for `AEGIS_MASTER_KEY` | High | Audit `compliance_engine.py` line 196 and 240 — replace fallback default with a startup `ValueError` so misconfiguration is never silent. |
| `SUPABASE_ANON_KEY` is not validated by `validate_startup_secrets()` in `secure_config.py` | Medium | Add to the existing startup validation in a follow-up. |
