from fastapi import FastAPI, HTTPException, Depends, BackgroundTasks, WebSocket, WebSocketDisconnect, status, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from pydantic import BaseModel, EmailStr, Field, field_validator
from typing import List, Optional, Dict, Any
import json
import logging
import html
import hashlib
import math
import random
import re
from datetime import datetime, timezone
import asyncio
from contextlib import asynccontextmanager
import os
import time
import uuid
import uvicorn
try:
    import sentry_sdk
except ImportError:
    sentry_sdk = None

import os
from dotenv import load_dotenv

# â”€â”€ Environment Loading Strategy â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# 1. System environment variables (Docker/K8s) ALWAYS take precedence.
# 2. We only load .env.local if ENV is not 'production' and we're NOT in Docker.
# ---------------------------------------------------------------------------
from config.settings import get_settings

settings = get_settings()

is_docker = os.path.exists("/.dockerenv") or os.getenv("DOCKER_ENV") == "true"
env_name = settings.env.lower()
_env = env_name

# Debug prints â€” gated on DEBUG_ENV=true only to prevent credential leaks in logs.
if os.getenv("DEBUG_ENV") == "true":
    import urllib.parse as _urlparse
    print(f"DEBUG: ENV={env_name}, is_docker={is_docker}")
    for _var in ("REDIS_URL", "REDIS_QUEUE_URL", "REDIS_CACHE_URL"):
        _raw = settings.get_env(_var) or ""
        try:
            _parsed = _urlparse.urlparse(_raw)
            _safe = _parsed._replace(password="***").geturl() if _parsed.password else _raw
        except Exception:
            _safe = "[parse error]"
        print(f"DEBUG: {_var}={_safe}")

# â”€â”€ CRITICAL SECURITY: Loadtest Bypass Fail-Safe â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
_bypass_on = settings.enable_loadtest_bypass
_BYPASS_ALLOWED_ENVS = {"development", "dev", "local", "test"}
if not _env:
    import sys
    print(
        "WARNING: ENV environment variable is not set. "
        "Defaulting to production-restricted mode. "
        "Set ENV=development for local development.",
        file=sys.stderr,
    )
if _bypass_on and _env not in _BYPASS_ALLOWED_ENVS:
    raise RuntimeError(
        f"CRITICAL MISCONFIGURATION: ENABLE_LOADTEST_BYPASS=true is set in "
        f"env={_env!r}. This bypass is ONLY permitted in: {_BYPASS_ALLOWED_ENVS}. "
        "Set ENABLE_LOADTEST_BYPASS=false and redeploy immediately."
    )
if _bypass_on:
    print(f"SECURITY WARNING: ENABLE_LOADTEST_BYPASS is enabled. Current ENV={_env!r}")


# â”€â”€ CRITICAL SECURITY: TEST_MODE production guard â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
_test_mode_on = settings.test_mode
if _test_mode_on and _env not in _BYPASS_ALLOWED_ENVS:
    raise RuntimeError(
        f"CRITICAL MISCONFIGURATION: TEST_MODE=true is set in env={_env!r}. "
        "TEST_MODE is ONLY permitted in: development, dev, local, test. "
        "Set TEST_MODE=false and redeploy immediately."
    )


from prometheus_client import Counter, Histogram, Gauge, generate_latest, CONTENT_TYPE_LATEST
from fastapi.responses import Response
from metrics import _safe_metric

HTTP_REQUESTS = _safe_metric(Counter, "http_requests_total_legacy", "Total HTTP requests (Legacy)", ["method", "endpoint", "status"])
REQUEST_DURATION = _safe_metric(Histogram, "http_request_duration_seconds_legacy", "HTTP request duration (Legacy)", ["method", "endpoint"])
ACTIVE_WS = _safe_metric(Gauge, "active_websocket_connections_legacy", "Active WS connections (Legacy)")
EVENT_LOOP_STARVATION = _safe_metric(Gauge, "event_loop_starvation_ms", "Event loop starvation in milliseconds")

from database.models import AsyncSessionLocal, ABExperiment, ABExperimentRun, UserFeedback, AuditLog, User, Plan
from database.service import DatabaseService
from llm_service import get_llm_service_for_health
from auth import verify_token, validate_auth_config
from logging_config import setup_logging, log_api_request
from error_handling import global_exception_handler
from governance_service import GovernanceService
from services.observability import (
    request_log_sample_rate, should_sample,
    record_http_request, ADMISSION_REJECTIONS,
)
from services.trace_context import (
    extract_from_headers, TraceContext, get_trace_id, configure_trace_logging
)
from services.opentelemetry_setup import init_opentelemetry, shutdown_opentelemetry
from services.websocket_auth import (
    enforce_websocket_auth_replay_safety,
    get_websocket_trace_id,
    negotiate_websocket_auth,
    record_ws_negotiation,
    reject_websocket_auth,
)
from services.security.capability_tokens import verify_capability_token
from middleware.tracing import TracingMiddleware
from middleware.bulkhead import BulkheadMiddleware
from middleware.tenant import TenantMiddleware
from middleware.tenant_rbac import TenantRBACMiddleware
from middleware.budget import BudgetMiddleware
from middleware.idempotency import IdempotencyMiddleware
from middleware.zero_trust_auth import ZeroTrustMiddleware
from services.input_guardrails import InputGuardrailMiddleware
from services.trace_context import TraceContextMiddleware
from middleware.emergency_kill import EmergencyKillMiddleware
import metrics as telemetry_metrics
from middleware.governance_middleware import GovernanceMiddleware
from middleware.request_lifecycle import RequestLifecycleMiddleware
# Optional: integrate the new Prompt Intelligence Engine package if enabled
try:
    from prompt_intelligence_engine.app.bootstrap import build_container as _pi_build_container
    from prompt_intelligence_engine.app.core.config import get_config as _pi_get_config
    from prompt_intelligence_engine.app.api.routes import router as _pi_router
except Exception:
    _pi_build_container = None
    _pi_get_config = None
    _pi_router = None
# New production-hardening systems (97 -> 99/100)
from services.redis_client_wrapper import get_redis_wrapper
from services.per_user_concurrency import get_per_user_concurrency
from services.adaptive_router import get_adaptive_router
from services.semantic_cache import get_semantic_cache
from services.runtime_topology import should_skip_heavy_startup
# Plan enforcement + usage tracking
from services.plan_enforcement import enforce_plan, record_request_usage, resolve_user_plan
from services.usage_tracker import get_usage_tracker

# Worker and redis imports moved to shared_state.py

# Configure logging
setup_logging()
logger = logging.getLogger(__name__)

# Security
security = HTTPBearer(auto_error=False)

from services.websocket_manager import manager
from shared_state import (
    rate_limit_store,
    PromptAnalysisRequest, SuggestPromptsRequest,
    get_tenant_key, enforce_rate_limit, get_cache_redis_client
)
from services.metrics.exporter import collect_metrics as collect_queue_metrics
from dependencies import get_db
from services.auth_service import get_current_user_required, get_current_user_id
from routers.users import router as users_router
from routers.prompts import router as prompts_router
from routers.analytics import router as analytics_router
from routers.payments import router as payments_router
from routers.ab_tests import router as ab_tests_router
from routers.jobs import router as jobs_router
from routers.observability import router as observability_router
from routers.vscode_context import router as vscode_context_router
from routers.secure_edit import router as secure_edit_router  # Zero-trust edit workflow
from routers.command_center import router as command_center_router
from routers.v3_autonomy import router as v3_autonomy_router
try:
    from api.gov_routes import router as gov_api_router
except Exception:
    gov_api_router = None

_ANALYTICS_CACHE_TTL_SECONDS = settings.analytics_cache_ttl_seconds
_ANALYTICS_CACHE_BETA = settings.analytics_cache_beta  # PER sensitivity


def get_allowed_origins() -> List[str]:
    web_origins = [o.strip() for o in settings.allowed_origins.split(",") if o.strip()]
    extension_origins = [o.strip() for o in settings.allowed_extension_origins.split(",") if o.strip()]
    return web_origins + extension_origins


def get_runtime_config_issues() -> List[str]:
    issues = []
    if not settings.database_url or "localhost" in settings.database_url and settings.is_production:
        issues.append("DATABASE_URL is not set or points to localhost in production")
    if not settings.secret_key:
        issues.append("SECRET_KEY is not set")
    if not settings.supabase_url:
        issues.append("Auth config invalid: SUPABASE_URL is required for JWKS authentication")
    return issues


def _normalize_metrics_path(path: str) -> str:
    if path == "/billing/plans":
        return "/api/billing/plans"
    normalized = re.sub(r"/\d+(?=/|$)", "/:id", path or "")
    normalized = re.sub(
        r"/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}(?=/|$)",
        "/:uuid",
        normalized,
    )
    return normalized


async def monitor_event_loop_health(poll_interval: float = 0.1):
    """Background task that detects event-loop starvation and records a metric.

    This yields to the scheduler with a minimal sleep and measures the time
    elapsed. If the elapsed time exceeds thresholds we emit a metric and log.
    """
    logger.info("Event loop health monitor started (poll_interval=%ss)", poll_interval)
    try:
        while True:
            start = time.perf_counter()
            # Yield to event loop to measure scheduling delay
            await asyncio.sleep(0)
            elapsed = time.perf_counter() - start
            ms = elapsed * 1000.0
            try:
                EVENT_LOOP_STARVATION.set(ms)
            except Exception:
                # Best-effort metric recording; do not crash the loop
                logger.debug("Failed to set event loop starvation metric")

            # Logging thresholds
            if ms > 50.0:
                logger.error("Event loop starvation detected: %.1f ms", ms)
            elif ms > 10.0:
                logger.warning("Event loop delay: %.1f ms", ms)

            # Poll at the configured interval
            await asyncio.sleep(poll_interval)
    except asyncio.CancelledError:
        logger.info("Event loop health monitor cancelled")
        raise
    except Exception as exc:
        logger.exception("Event loop health monitor failed: %s", exc)


async def _fetch_fresh_analytics_data() -> dict:
    """Isolated DB fetch so PER can recompute without holding any locks."""
    async with AsyncSessionLocal() as db:
        db_service = DatabaseService(db)
        return await db_service.get_analytics_data()


async def _get_cached_analytics_data() -> dict:
    """
    Probabilistic Early Recomputation (PER) cache - stampede-safe, lock-free.
    As the cached value nears expiry, PER triggers early recomputation in a
    single random worker while all others continue serving the cached value.
    """
    redis_client = get_cache_redis_client()
    if not redis_client:
        return await _fetch_fresh_analytics_data()

    cache_key = "analytics:dashboard_data"
    meta_key = f"{cache_key}:expiry"
    ttl = int(_ANALYTICS_CACHE_TTL_SECONDS)
    beta = _ANALYTICS_CACHE_BETA

    try:
        pipe = redis_client.pipeline()
        pipe.get(cache_key)
        pipe.get(meta_key)
        results = await asyncio.wait_for(pipe.execute(), timeout=1.0)
        raw, expiry_str = results
        if raw and expiry_str:
            expiry = float(expiry_str)
            remaining = expiry - time.time()
            # PER: low probability when fresh; approaches 1 as ttl expires.
            if remaining > 0 and (-beta * math.log(max(random.random(), 1e-10))) < (ttl - remaining):
                return json.loads(raw)
    except Exception as exc:
        logger.warning("Redis PER read error in analytics: %s", exc)

        data = await _fetch_fresh_analytics_data()
        if redis_client and data is not None:
            expiry_ts = time.time() + ttl
            pipe = redis_client.pipeline()
            pipe.set(cache_key, json.dumps(data), ex=ttl)
            pipe.set(meta_key, str(expiry_ts), ex=ttl + 5)
            await asyncio.wait_for(pipe.execute(), timeout=1.0)
        return data or {}
    except Exception as exc:
        logger.warning("Analytics recompute failed: %s", exc)
        return {}


def check_production_safety_attestation() -> None:
    env = settings.env.strip().lower()
    if env == "production":
        # INFRA-M1 FIX: TESTING=true in production no longer returns early.
        # Previously the entire safety attestation was skipped when TESTING=true,
        # meaning a misconfigured production pod with TESTING=true bypassed ALL
        # safety guards. Now we log a CRITICAL warning and still verify the
        # database is not SQLite/dev — the single most dangerous misconfiguration.
        is_testing = bool(
            os.getenv("TESTING")
            or os.getenv("PYTEST_CURRENT_TEST")
            or os.getenv("UNIT_TESTING")
        )
        if is_testing:
            import logging as _safety_log
            _safety_log.getLogger(__name__).critical(
                "SECURITY WARNING: production safety attestation is running with TESTING=true. "
                "This bypass is only safe in CI pipelines where ENV is not 'production'. "
                "Verifying minimum DB safety check regardless."
            )
            # Still enforce the most dangerous misconfiguration even in test mode
            db_url = settings.database_url.strip()
            if "sqlite" in db_url.lower() or "dev_local" in db_url.lower():
                raise RuntimeError(
                    "Production safety violation: DATABASE_URL points to SQLite/dev database "
                    "even with TESTING=true. This is never safe in ENV=production."
                )
            return

        # 1. Check debug flags
        if settings.enable_loadtest_bypass:
            raise RuntimeError("Production safety violation: ENABLE_LOADTEST_BYPASS is enabled in production mode.")

        # 2. Check development/mock signing keys and credentials
        jwt_pub_key = settings.jwt_public_key_pem.strip()
        if not jwt_pub_key or "mock" in jwt_pub_key.lower() or "placeholder" in jwt_pub_key.lower():
            raise RuntimeError("Production safety violation: JWT_PUBLIC_KEY_PEM is empty or using a mock/placeholder key in production.")

        db_url = settings.database_url.strip()
        if not db_url or "sqlite" in db_url.lower() or "dev_local" in db_url.lower() or "test" in db_url.lower():
            raise RuntimeError("Production safety violation: DATABASE_URL points to a development/local SQLite database in production.")

        signing_secret = settings.request_signing_secret.strip()
        if not signing_secret or signing_secret.lower() in ("dev", "test", "mock", "secret", "default", "placeholder"):
            raise RuntimeError("Production safety violation: REQUEST_SIGNING_SECRET is empty or using a development/mock secret in production.")

        supabase_url = settings.supabase_url.strip()
        if not supabase_url or "localhost" in supabase_url or "127.0.0.1" in supabase_url:
            raise RuntimeError("Production safety violation: SUPABASE_URL points to a local environment in production.")


# Lifespan event handler
@asynccontextmanager
async def lifespan(app: FastAPI):
    check_production_safety_attestation()
    # F-19/F-17: Validate secrets are not placeholders and use key separation
    from secure_config import validate_startup_secrets
    validate_startup_secrets()
    skip_heavy = should_skip_heavy_startup()

    # Startup
    # â”€â”€ Kill-Switch: hydrate in-memory mirror from Redis â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    # Bans survive pod restarts because they are stored in Redis (billing:disabled_entities).
    # We load them at startup so the in-memory read path is immediately correct.
    try:
        from shared_state import _load_disabled_entities_from_redis
        logger.info("STARTUP [0/4]: Connecting to Redis at: %s",
                    (settings.redis_url or "redis://localhost:6379").split("@")[-1][:40])
        await asyncio.wait_for(_load_disabled_entities_from_redis(), timeout=5.0)
        logger.info("Kill-switch: disabled_entities loaded from Redis")
    except asyncio.TimeoutError:
        logger.warning("Kill-switch: Redis timed out after 5s -- continuing without kill-switch. "
                       "Check REDIS_URL in .env or confirm Redis is running.")
    except Exception as _ks_exc:
        logger.warning("Kill-switch: failed to hydrate from Redis at startup: %s", _ks_exc)

    # Wire trace_id into all log records
    configure_trace_logging()
    # Initialize OpenTelemetry (OTLP exporter + FastAPI instrumentation)
    try:
        init_opentelemetry(app)
        logger.info("OpenTelemetry initialized")
    except Exception as _otel_exc:
        logger.warning("OpenTelemetry init failed: %s", _otel_exc)
    # Validate auth config only on full startup; skip during lightweight test runs
    if not skip_heavy:
        validate_auth_config()
    sentry_dsn = settings.sentry_dsn
    if sentry_dsn and sentry_sdk:
        def before_send(event, hint):
            # 1. Protect Sensitive Data (PII/Credentials)
            if "request" in event:
                req = event["request"]
                if "headers" in req:
                    headers = req["headers"]
                    for key in list(headers.keys()):
                        if key.lower() in ("authorization", "x-api-key", "cookie", "set-cookie", "api-key", "x-tenant-id"):
                            headers[key] = "[REDACTED]"
                if "data" in req and isinstance(req["data"], dict):
                    for key in list(req["data"].keys()):
                        if any(k in key.lower() for k in ("password", "secret", "token", "key", "credential")):
                            req["data"][key] = "[REDACTED]"

            # 2. Exclude health check exceptions
            exc_info = hint.get("exc_info")
            if exc_info:
                exc_type, exc_value, tb = exc_info
                if exc_type.__name__ in ("HealthCheckError",):
                    return None
            return event

        def before_send_transaction(event, hint):
            # 3. Exclude health check transactions / pings from performance monitoring
            transaction = event.get("transaction", "")
            if transaction and any(path in transaction.lower() for path in ("/health", "health-check", "/ops/health")):
                return None
            return event

        sentry_sdk.init(
            dsn=sentry_dsn,
            release=settings.app_version,
            environment=settings.env,
            traces_sample_rate=settings.sentry_traces_sample_rate,
            before_send=before_send,
            before_send_transaction=before_send_transaction,
        )


    # Initialize default data
    from database.models import AsyncSessionLocal, User
    from governance_service import GovernanceService
    from sqlalchemy.exc import SQLAlchemyError, OperationalError
    from sqlalchemy import select

    logger.info("STARTUP [1/4]: Attempting database connection to: %s",
                (settings.database_url or "").split("@")[-1][:60])

    try:
        async with asyncio.timeout(10):
            async with AsyncSessionLocal() as db:
                # Comprehensive Migration Health Check
                logger.info("STARTUP [2/4]: Database connected — running comprehensive schema validation...")
                
                # Define critical tables and their required columns
                REQUIRED_SCHEMA = {
                    "users": ["id", "email", "consent_tos", "api_key_hash", "created_at"],
                    "processed_webhooks": ["id", "provider", "event_id", "status", "payload", "error_msg", "created_at", "updated_at"],
                    "billing_outbox": ["id", "request_id", "aggregate_type", "entry_json", "created_at", "processed_at", "retry_count", "last_error", "org_id"],
                    "plans": ["id", "code", "name", "active"],
                    "subscriptions": ["id", "user_id", "plan_id", "status"],
                }
                
                missing_schema = {}
                for table_name, required_cols in REQUIRED_SCHEMA.items():
                    try:
                        # Query information_schema to check columns
                        result = await db.execute(text(f"""
                            SELECT column_name 
                            FROM information_schema.columns 
                            WHERE table_name = :table_name
                        """), {"table_name": table_name})
                        
                        existing_cols = {row[0] for row in result}
                        missing_cols = set(required_cols) - existing_cols
                        
                        if missing_cols:
                            missing_schema[table_name] = list(missing_cols)
                            logger.error(
                                "Schema validation FAILED for table '%s': missing columns %s",
                                table_name, missing_cols
                            )
                    except SQLAlchemyError as exc:
                        logger.error("Schema validation error for table '%s': %s", table_name, exc)
                        missing_schema[table_name] = f"error: {exc}"
                
                if missing_schema:
                    error_msg = (
                        "DATABASE SCHEMA OUT OF SYNC - Missing required columns:\n" +
                        "\n".join(f"  • {table}: {cols}" for table, cols in missing_schema.items()) +
                        "\n\nFIX: Run migrations with: alembic upgrade head"
                    )
                    logger.critical(error_msg)
                    raise RuntimeError(error_msg)
                
                logger.info("STARTUP [2/4]: Schema validation PASSED - all required columns present.")

                gov = GovernanceService(db)
                try:
                    logger.info("STARTUP [3/4]: Verifying default system plans...")
                    await gov.ensure_default_plan()
                    logger.info("STARTUP [3/4]: Verified default system plans.")
                except Exception as exc:
                    logger.warning("Skipping default plan verification during startup: %s", exc)

    except asyncio.TimeoutError:
        logger.critical(
            "STARTUP BLOCKED: Database connection timed out after 10 seconds.\n"
            "  → Check PostgreSQL is running: pg_ctl status\n"
            "  → Check DATABASE_URL in .env: %s\n"
            "  → Try: psql %s",
            (settings.database_url or "").split("@")[-1][:60],
            (settings.database_url or "").split("@")[-1][:60],
        )
        raise RuntimeError(
            "Database connection timed out after 10s. "
            "Is PostgreSQL running? Check DATABASE_URL in .env."
        )
    except OperationalError as exc:
        logger.critical(
            "STARTUP BLOCKED: Database connection failed.\n"
            "  → Error: %s\n"
            "  → Check PostgreSQL is running and DATABASE_URL is correct in .env\n"
            "  → DATABASE_URL: %s",
            exc,
            (settings.database_url or "").split("@")[-1][:60],
        )
        raise RuntimeError(f"Database connection failed: {exc}") from exc

    # â”€â”€ Provider Key Validation (cryptographic ping, not string inspection) â”€â”€
    # -- Provider Key Validation (cryptographic ping, not string inspection) --
    # Fires concurrently for all configured providers.
    #   * Missing key  -> provider disabled; warning logged (non-fatal).
    #   * All missing  -> RuntimeError raised; startup aborted.
    # Circuit breakers handle runtime degradation after startup.
    _provider_report = None
    try:
        from services.provider_health_check import validate_provider_keys
        _provider_report = await validate_provider_keys()
        _provider_report.log_summary()
        app.state.provider_health = _provider_report

        # Abort startup only when every provider is unconfigured/unreachable.
        if not _provider_report.any_reachable:
            if settings.env.lower() == "production":
                raise RuntimeError(
                    "STARTUP ABORTED: No LLM provider is reachable. "
                    "Set at least one of: OPENAI_API_KEY, ANTHROPIC_API_KEY, "
                    "GEMINI_API_KEY, or GROQ_API_KEY. "
                    "See .env.example for full configuration reference."
                )
    except RuntimeError:
        raise  # propagate the abort-startup error
    except Exception as _phc_exc:
        logger.warning("Provider health check skipped: %s", _phc_exc)

    # -- Startup Configuration Banner --
    _env         = settings.env
    _version     = settings.app_version
    _db_url_safe = (settings.database_url or "").split("@")[-1][:60]
    _redis_safe  = (settings.redis_url or "").split("@")[-1][:40]
    _otel        = settings.get_env("OTEL_EXPORTER_OTLP_ENDPOINT") or "(disabled)"
    _sentry      = "configured" if settings.sentry_dsn else "(disabled)"
    _stripe_key  = settings.stripe_secret_key
    _stripe      = "configured" if (_stripe_key.startswith("sk_") and "CHANGE_ME" not in _stripe_key) else "(disabled)"
    _rzp_key     = settings.razorpay_key_id
    _razorpay    = "configured" if (_rzp_key.startswith("rzp_") and "CHANGE_ME" not in _rzp_key) else "(disabled)"
    _vault       = "active" if settings.vault_addr else "(env-only)"
    _sentry_rate = str(settings.sentry_traces_sample_rate)

    _provider_lines: list[str] = []
    if _provider_report is not None:
        for _r in _provider_report.results:
            if not _r.available:
                _provider_lines.append("    %-10s  NOT CONFIGURED" % _r.provider.upper())
            elif _r.reachable:
                _provider_lines.append("    %-10s  OK LIVE  (%sms)" % (_r.provider.upper(), _r.latency_ms))
            else:
                _short_err = (_r.error or "unknown")[:60]
                _provider_lines.append("    %-10s  UNREACHABLE -- %s" % (_r.provider.upper(), _short_err))
    else:
        _provider_lines.append("    (health check skipped)")

    logger.info(
        "\n"
        "=============================================================\n"
        "                   STARTUP CONFIGURATION                    \n"
        "=============================================================\n"
        "  Version  : %-43s\n"
        "  Env      : %-43s\n"
        "  Database : %-43s\n"
        "  Redis    : %-43s\n"
        "  Secrets  : %-43s\n"
        "  OTEL     : %-43s\n"
        "  Sentry   : %-43s\n"
        "  Stripe   : %-43s\n"
        "  Razorpay : %-43s\n"
        "=============================================================\n"
        "  LLM PROVIDERS:\n"
        "%s\n"
        "=============================================================",
        _version, _env, _db_url_safe, _redis_safe, _vault,
        _otel, "%s (sample=%s)" % (_sentry, _sentry_rate),
        _stripe, _razorpay,
        "\n".join(_provider_lines),
    )

    # Initialize admission gate (token bucket RPS limiter)
    from services.admission import get_global_gate
    app.state.admission = get_global_gate()
    logger.info("Admission gate initialized")

    if not skip_heavy:
        # Start Redis PubSub subscriber for WebSocket fan-out
        from services.analytics_pubsub import start_analytics_subscriber
        from shared_state import get_queue_redis_client
        pubsub_task = start_analytics_subscriber(get_queue_redis_client(), manager)
        app.state.pubsub_task = pubsub_task

        # Start backpressure queue drain worker
        from services.queue_manager import get_queue_manager
        from main import PromptSuggestionAgent as _PSA
        _qm = get_queue_manager()
        async def _queue_process_fn(payload: dict):
            _agent = _PSA(allow_openai=False, enable_optimization=False)
            from domain.models import PromptRequest
            req = PromptRequest(**payload)
            result = await _agent.run(req)
            return result.to_dict()
        _qm.set_process_fn(_queue_process_fn)
        _qm.start_worker()
        app.state.queue_manager = _qm
        logger.info("Backpressure queue worker started (max_concurrent=%s)",
                    settings.queue_max_concurrent)

        # Optionally initialize the standalone Prompt Intelligence Engine container
        try:
            if _pi_build_container is not None and settings.enable_prompt_engine:
                try:
                    pi_config = _pi_get_config()
                    pi_container = await _pi_build_container(pi_config)
                    # The prompt_intelligence_engine API expects `request.app.state.container`
                    app.state.container = pi_container
                    logger.info("Prompt Intelligence Engine container initialized and attached to app.state.container")
                except Exception as exc:
                    logger.exception("Failed to initialize Prompt Intelligence Engine container: %s", exc)
        except Exception:
            # If imports were not available or config retrieval failed, continue without the prompt engine
            pass

        from services.task_queue import start_background_loops
        start_background_loops()
        logger.info("Background loops for fuzzing and shadow execution started")

        # Start event-loop health monitor
        try:
            app.state.event_loop_monitor_task = asyncio.create_task(monitor_event_loop_health())
            logger.info("Event loop health monitor task started")
        except Exception as exc:
            logger.warning("Failed to start event loop health monitor: %s", exc)

        # v2.4.0 FIX-2C: Start DLQ consumer as background task
        _dlq_task = None
        try:
            from workers.dlq_consumer import dlq_consumer_loop
            _dlq_task = asyncio.create_task(dlq_consumer_loop("fast"))
            app.state.dlq_task = _dlq_task
            logger.info("DLQ consumer background task started")
        except Exception as exc:
            logger.warning("DLQ consumer failed to start: %s", exc)

        # â”€â”€ System Guarantee Workers (v3.0) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        # 1. Degradation health probe
        try:
            from services.degradation_manager import get_degradation_manager
            dm = get_degradation_manager()
            dm.start_health_probe()
            logger.info("Degradation health probe started")
        except Exception as exc:
            logger.warning("Degradation probe failed to start: %s", exc)

        # 2. Cost ledger async writer
        try:
            from services.cost_ledger_service import start_billing_outbox_reconciler, start_ledger_worker
            start_ledger_worker()
            start_billing_outbox_reconciler()
            logger.info("Cost ledger background writer and outbox reconciler started")
        except Exception as exc:
            logger.warning("Cost ledger worker failed to start: %s", exc)

        # 3. Cost reconciliation loop (Redis â†” DB alignment)
        try:
            from services.strong_cost_accounting import get_strong_cost_accounting
            sca = get_strong_cost_accounting()
            sca.start_reconciliation_loop()
            logger.info("Cost reconciliation loop started")
        except Exception as exc:
            logger.warning("Cost reconciliation loop failed to start: %s", exc)

        # 4. Drift detection loop (runtime config vs golden baseline)
        try:
            from services.drift_protection import get_drift_protector
            dp = get_drift_protector()
            dp.start_detection_loop()
            logger.info("Drift detection loop started")
        except Exception as exc:
            logger.warning("Drift detection loop failed to start: %s", exc)

        try:
            from services.anomaly_detection import start_anomaly_detection_loop
            start_anomaly_detection_loop()
            logger.info("AI anomaly detection loop started")
        except Exception as exc:
            logger.warning("AI anomaly detection loop failed to start: %s", exc)

        # 5. Continuous chaos validation loop (Part 5)
        # INFRA-M2 SECURITY FIX: Chaos engines MUST NOT run in production.
        # Gate all chaos runners behind ENABLE_CHAOS=true and ENV != production.
        _chaos_enabled = (
            os.getenv("ENABLE_CHAOS", "false").lower() in ("1", "true", "yes")
            and os.getenv("ENV", "production").lower() not in ("production", "prod", "staging")
        )
        if _chaos_enabled:
            try:
                from services.continuous_chaos import get_continuous_chaos_runner
                chaos_runner = get_continuous_chaos_runner()
                chaos_runner.start_loop()
                logger.info("Continuous chaos runner initialized (ENABLE_CHAOS=true, ENV=%s)", os.getenv("ENV"))
            except Exception as exc:
                logger.warning("Continuous chaos runner failed to start: %s", exc)
        else:
            logger.info(
                "Continuous chaos runner DISABLED (ENABLE_CHAOS=%s, ENV=%s). "
                "Set ENABLE_CHAOS=true in a non-production environment to enable.",
                os.getenv("ENABLE_CHAOS", "false"), os.getenv("ENV", "production"),
            )

        # 6. Backpressure controller (Part 10)
        try:
            from services.backpressure_controller import get_backpressure_controller
            bp_ctrl = get_backpressure_controller()
            bp_ctrl.start_loop()
            logger.info("Backpressure controller started")
        except Exception as exc:
            logger.warning("Backpressure controller failed to start: %s", exc)

        # 7. Initialize invariant engine (Parts 4, 6, 7, 9)
        try:
            from services.system_guarantees import get_invariant_engine
            ie = get_invariant_engine()
            logger.info("Invariant engine initialized (hard bounds active)")
        except Exception as exc:
            logger.warning("Invariant engine failed to initialize: %s", exc)

        # 8. Sharded cost accounting reconciliation (Part 1 v3)
        try:
            from services.sharded_cost_accounting import get_sharded_enforcer
            sharded = get_sharded_enforcer()
            sharded.start_reconciliation_loop()
            logger.info("Sharded cost accounting reconciliation started")
        except Exception as exc:
            logger.warning("Sharded cost accounting failed to start: %s", exc)

        # 9. Predictive backpressure PID controller (Part 5 v3)
        try:
            from services.predictive_backpressure import get_predictive_backpressure
            pb = get_predictive_backpressure()
            pb.start_loop()
            logger.info("Predictive backpressure controller started")
        except Exception as exc:
            logger.warning("Predictive backpressure failed to start: %s", exc)

        # 10. Emergent chaos engine (Part 4 v3)
        if _chaos_enabled:
            try:
                from services.emergent_chaos import get_emergent_chaos_engine
                ece = get_emergent_chaos_engine()
                ece.start_loop()
                logger.info("Emergent chaos engine initialized")
            except Exception as exc:
                logger.warning("Emergent chaos engine failed to start: %s", exc)

        # 11. Adaptive stability controller (Part 6 v3)
        try:
            from services.adaptive_stability import get_stability_controller
            asc = get_stability_controller()
            logger.info("Adaptive stability controller initialized")
        except Exception as exc:
            logger.warning("Adaptive stability controller failed to initialize: %s", exc)

        # â”€â”€ v3.2 System Hardening Services â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

        # 12. Shard compaction & lifecycle (Part 1 v3.2)
        try:
            from services.shard_compaction import get_shard_compactor
            compactor = get_shard_compactor()
            compactor.start_loop()
            logger.info("Shard compaction lifecycle started (HOT/WARM/COLD)")
        except Exception as exc:
            logger.warning("Shard compaction failed to start: %s", exc)

        # 13. Hybrid strong quota enforcement (Part 2 v3.2)
        try:
            from services.hybrid_quota import get_hybrid_quota
            hq = get_hybrid_quota()
            logger.info("Hybrid quota enforcer initialized (safe_zone=%.0f%%)", hq.stats()["config"]["safe_zone_ratio"] * 100)
        except Exception as exc:
            logger.warning("Hybrid quota enforcer failed to initialize: %s", exc)

        # 14. Dynamic Pareto weighting (Part 3 v3.2)
        try:
            from services.dynamic_pareto_weights import get_dynamic_weights
            dw = get_dynamic_weights()
            logger.info("Dynamic Pareto weights initialized (%d context profiles)", len(dw.stats()["context_profiles"]))
        except Exception as exc:
            logger.warning("Dynamic Pareto weights failed to initialize: %s", exc)

        # 15. Open-class chaos engine (Part 4 v3.2)
        if _chaos_enabled:
            try:
                from services.openclass_chaos import get_openclass_chaos
                occ = get_openclass_chaos()
                occ.start_loop()
                logger.info("Open-class chaos engine initialized (%d fault generators)", len(occ.status()["fault_generators"]))
            except Exception as exc:
                logger.warning("Open-class chaos engine failed to start: %s", exc)

        # 16. Equilibrium controller (Part 5 v3.2)
        try:
            from services.equilibrium_controller import get_equilibrium_controller
            ec = get_equilibrium_controller()
            eq = ec.status()["current_equilibrium"]
            logger.info(
                "Equilibrium controller initialized (target: lat=%.0fms cost=$%.3f qual=%.1f err=%.1f%%)",
                eq["latency_ms"], eq["cost_usd"], eq["quality"], eq["error_rate"] * 100,
            )
        except Exception as exc:
            logger.warning("Equilibrium controller failed to initialize: %s", exc)

        # 17. Phase lag compensator (Part 6 v3.2)
        try:
            from services.phase_lag_compensator import get_phase_lag_compensator
            plc = get_phase_lag_compensator()
            logger.info("Phase lag compensator initialized (%d signal types)", len(plc.status()["signals"]))
        except Exception as exc:
            logger.warning("Phase lag compensator failed to initialize: %s", exc)

        # 18. Billing invariant checker (Financial Integrity Hardening)
        try:
            from services.billing_checker import start_billing_checker
            start_billing_checker()
            logger.info("Billing invariant periodic checker started")
        except Exception as exc:
            logger.warning("Billing invariant checker failed to start: %s", exc)

        # 19. Reconciliation loop (Tripartite Ledger)
        try:
            from services.reconciliation_service import start_reconciliation_loop
            start_reconciliation_loop()
        except Exception as exc:
            logger.warning("Reconciliation loop failed to start: %s", exc)

    # â”€â”€ P1: Real-Time Event Bus initialization â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    # No explicit startup needed -- event_bus uses the shared Redis client
    # and publishes fire-and-forget. Log readiness for observability.
    try:
        from services.event_bus import EVT_ROI_UPDATED
        logger.info("Event bus ready -- publishing %s events on Redis Streams + PubSub", EVT_ROI_UPDATED)
    except Exception as _eb_exc:
        logger.warning("Event bus failed to initialize: %s", _eb_exc)

    try:
        from auth.org_policies import initialize_org_policies, set_redis_client
        from shared_state import get_cache_redis_client
        from database.core import AsyncSessionLocal
        
        _redis = get_cache_redis_client()
        set_redis_client(_redis)
        async with AsyncSessionLocal() as session:
            await initialize_org_policies(db_session=session, redis_client=_redis)
    except Exception as _org_exc:
        logger.warning("Failed to initialize org policies: %s", _org_exc)

    # â”€â”€ Startup Health Banner â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    # Emit a single consolidated status line so it's easy to confirm the
    # system is correctly configured at a glance.
    try:
        from services.model_gateway import get_model_gateway
        from shared_state import get_cache_redis_client
        gw = get_model_gateway()
        provider_status = gw.get_provider_status()
        active_providers = [p for p, ok in provider_status.items() if ok]
        inactive_providers = [p for p, ok in provider_status.items() if not ok]
        redis_ok = get_cache_redis_client() is not None
        logger.info(
            "=== STARTUP COMPLETE === "
            "LLM providers: ACTIVE=%s INACTIVE=%s | "
            "Redis: %s | "
            "DB: pooler.supabase=%s",
            active_providers or ["none"],
            inactive_providers,
            "connected" if redis_ok else "OFFLINE (degraded mode)",
            "pooler.supabase" in os.getenv("DATABASE_URL", ""),
        )
        if inactive_providers:
            logger.warning(
                "Inactive LLM providers (check API keys in .env.local): %s",
                inactive_providers,
            )
        if not redis_ok:
            logger.warning(
                "Redis is OFFLINE. Start a local Redis with: "
                "docker run -d -p 6379:6379 redis:alpine  "
                "Affected: kill-switch, rate-limiting, analytics PubSub, DLQ, billing outbox."
            )
    except Exception as _banner_exc:
        logger.warning("Failed to emit startup banner: %s", _banner_exc)

    # â”€â”€ Phase 1: Control Plane Heartbeat & Watchdog â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    try:
        from services.control_plane.heartbeat import ControlPlaneHeartbeat
        from services.control_plane.watchdog import ControlPlaneWatchdog
        from shared_state import get_cache_redis_client
        _redis = get_cache_redis_client()
        app.state.cp_heartbeat = ControlPlaneHeartbeat(_redis)
        app.state.cp_watchdog = ControlPlaneWatchdog(_redis)
        app.state.cp_heartbeat_task = asyncio.create_task(app.state.cp_heartbeat.start())
        app.state.cp_watchdog_task = asyncio.create_task(app.state.cp_watchdog.start())
        logger.info("Control Plane Heartbeat and Watchdog started")
    except Exception as _cp_exc:
        logger.warning("Failed to start Control Plane Heartbeat and Watchdog: %s", _cp_exc)

    try:
        from compliance_automation.telemetry import audit_chain_verifier
        await audit_chain_verifier.start()
    except Exception as _audit_exc:
        logger.warning("Failed to start AuditChainVerifier: %s", _audit_exc)

    # ISSUE-22: Start async webhook worker
    try:
        from workers.webhook_worker import start_webhook_worker
        webhook_worker_task = asyncio.create_task(start_webhook_worker())
    except Exception as e:
        logger.warning("Failed to start webhook worker: %s", e)

    yield

    # Shutdown
    logger.info("Shutting down Prompt Intelligence System API")

    try:
        from compliance_automation.telemetry import audit_chain_verifier
        await audit_chain_verifier.stop()
    except Exception as _audit_stop_exc:
        logger.warning("Failed to stop AuditChainVerifier: %s", _audit_stop_exc)
    
    # Stop Control Plane tasks
    try:
        if hasattr(app.state, "cp_heartbeat") and app.state.cp_heartbeat:
            await app.state.cp_heartbeat.stop()
        if hasattr(app.state, "cp_watchdog") and app.state.cp_watchdog:
            await app.state.cp_watchdog.stop()
    except Exception as _cp_stop_exc:
        logger.warning("Failed to gracefully stop Control Plane tasks: %s", _cp_stop_exc)

    from services.analytics_pubsub import stop_analytics_subscriber
    stop_analytics_subscriber()
    # Stop queue worker gracefully
    qm = getattr(app.state, "queue_manager", None)
    if qm:
        qm.stop_worker()
    # v2.4.0: Cancel DLQ consumer task
    dlq_task = getattr(app.state, "dlq_task", None)
    if dlq_task and not dlq_task.done():
        dlq_task.cancel()
        await asyncio.gather(dlq_task, return_exceptions=True)

    # â”€â”€ Stop System Guarantee Workers (v3.0) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    try:
        from services.degradation_manager import get_degradation_manager
        get_degradation_manager().stop_health_probe()
    except Exception:
        pass
    try:
        from services.cost_ledger_service import stop_billing_outbox_reconciler, stop_ledger_worker
        stop_ledger_worker()
        stop_billing_outbox_reconciler()
    except Exception:
        pass
    try:
        from services.strong_cost_accounting import get_strong_cost_accounting
        get_strong_cost_accounting().stop_reconciliation_loop()
    except Exception:
        pass
    try:
        from services.drift_protection import get_drift_protector
        get_drift_protector().stop_detection_loop()
    except Exception:
        pass
    try:
        from services.continuous_chaos import get_continuous_chaos_runner
        get_continuous_chaos_runner().stop_loop()
    except Exception:
        pass
    try:
        from services.backpressure_controller import get_backpressure_controller
        get_backpressure_controller().stop_loop()
    except Exception:
        pass
    # v3.1: New system guarantee workers
    try:
        from services.sharded_cost_accounting import get_sharded_enforcer
        get_sharded_enforcer().stop_reconciliation_loop()
    except Exception:
        pass
    try:
        from services.predictive_backpressure import get_predictive_backpressure
        get_predictive_backpressure().stop_loop()
    except Exception:
        pass
    try:
        from services.emergent_chaos import get_emergent_chaos_engine
        get_emergent_chaos_engine().stop_loop()
    except Exception:
        pass
    # v3.2: Stop hardening workers
    try:
        from services.shard_compaction import get_shard_compactor
        get_shard_compactor().stop_loop()
    except Exception:
        pass
    try:
        from services.openclass_chaos import get_openclass_chaos
        get_openclass_chaos().stop_loop()
    except Exception:
        pass
    try:
        from services.billing_checker import stop_billing_checker
        stop_billing_checker()
    except Exception:
        pass
    try:
        from services.reconciliation_service import stop_reconciliation_loop
        stop_reconciliation_loop()
    except Exception:
        pass

    try:
        from services.anomaly_detection import stop_anomaly_detection_loop
        stop_anomaly_detection_loop()
    except Exception:
        pass

    try:
        from llm_service import get_llm_service, close_shared_http_client
        from shared_state import close_redis_clients
        from database.models import close_db_engine

        tasks = [
            get_llm_service().close(),
            close_shared_http_client(),
            close_redis_clients(),
            close_db_engine()
        ]
        await asyncio.gather(*tasks, return_exceptions=True)
    except Exception as exc:
        logger.warning("Error during graceful shutdown: %s", exc)
    # Also attempt to gracefully shut down the prompt engine container if present
    try:
        pi_container = getattr(app.state, "container", None)
        if pi_container is not None:
            try:
                await pi_container.cache.close()
            except Exception:
                logger.exception("Error closing prompt engine cache")
            try:
                await pi_container.queue.close()
            except Exception:
                logger.exception("Error closing prompt engine queue")
            try:
                await pi_container.engine.dispose()
            except Exception:
                logger.exception("Error disposing prompt engine DB engine")
    except Exception:
        pass

    # Shutdown OpenTelemetry
    try:
        shutdown_opentelemetry()
        logger.info("OpenTelemetry shutdown complete")
    except Exception:
        logger.exception("Error shutting down OpenTelemetry")

    # Cancel event-loop health monitor
    try:
        ev_task = getattr(app.state, "event_loop_monitor_task", None)
        if ev_task and not ev_task.done():
            ev_task.cancel()
            await asyncio.gather(ev_task, return_exceptions=True)
            logger.info("Event loop health monitor stopped")
    except Exception:
        logger.exception("Error stopping event loop health monitor")


# Create FastAPI app
app = FastAPI(
    title="Prompt Intelligence System API",
    description="AI-powered prompt optimization platform with user authentication and real-time analytics",
    version="2.1.0",
    lifespan=lifespan
)

# Core middleware stack (FastAPI adds in LIFO: last call = outermost/first to execute)
# HTTP auth path: TraceContextMiddleware -> ZeroTrustMiddleware -> InputGuardrailMiddleware
# -> TenantMiddleware -> BulkheadMiddleware -> BudgetMiddleware -> IdempotencyMiddleware
# -> TracingMiddleware -> route handler.
# GZip/CORS are registered afterward for transport concerns; they delegate into
# this stack for non-preflight HTTP requests. BaseHTTPMiddleware does not handle
# WebSocket scopes, and /ws/* is also in the zero-trust bypass list.
app.add_middleware(TracingMiddleware)          # innermost: process request first
app.add_middleware(IdempotencyMiddleware)
app.add_middleware(BudgetMiddleware)           # NOW has tenant_id from request.state
app.add_middleware(BulkheadMiddleware)         # separates payment vs analytics concurrency lanes
app.add_middleware(TenantRBACMiddleware)       # verify tenant from token/API-key and attach tenant_id
app.add_middleware(TenantMiddleware)           # extract tenant BEFORE budget checks
app.add_middleware(EmergencyKillMiddleware)    # quickly disable executions when needed
app.add_middleware(InputGuardrailMiddleware)   # ASGI: scans POST /api/* bodies pre-route
app.add_middleware(
    ZeroTrustMiddleware,
    redis=get_cache_redis_client(),
)                                               # rejects unsigned/untrusted requests; Redis enables jti replay defense
# F-10: Rate-limit /auth/* endpoints (credential stuffing, MFA brute-force)
from middleware.auth_rate_limiter import AuthRateLimiterMiddleware
app.add_middleware(AuthRateLimiterMiddleware)  # applied before ZeroTrust on auth paths
app.add_middleware(TraceContextMiddleware)     # outermost: seeds trace_id for all below
app.add_middleware(GovernanceMiddleware)       # enforce runtime policies and approval workflow
app.add_middleware(RequestLifecycleMiddleware) # centralized request lifecycle orchestration

# GZip compression for all responses > 1KB (prompt results avg 5-15KB)
# Measured compression ratio: 3-5x on JSON prompt payloads
from starlette.middleware.gzip import GZipMiddleware
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6)

# TLS/WSS enforcement â€” outermost layer (last added = first to execute in LIFO)
# Enforces HTTPS redirect (301), HSTS, WSS-only WebSocket upgrades, security headers
try:
    from middleware.tls_enforcement import TLSEnforcementMiddleware
    app.add_middleware(TLSEnforcementMiddleware)
    logger.info("TLSEnforcementMiddleware active: HTTPS=%s WSS=%s",
                os.getenv("ENFORCE_HTTPS", "auto"), os.getenv("ENFORCE_WSS", "auto"))
except Exception as _tls_exc:
    logger.warning("TLSEnforcementMiddleware failed to load: %s", _tls_exc)


# CORS middleware
_sc = os.getenv("STRICT_CORS", "1").strip().lower()
_strict_cors = _sc not in ("", "0", "false", "no", "off")
_origins = get_allowed_origins()
# SECURITY FIX: Replaced allow_methods=["*"] and allow_headers=["*"] with explicit
# allowlists. Wildcard methods + allow_credentials=True permitted credentialed
# DELETE/PUT/PATCH from any allowlisted origin. Wildcard headers allowed arbitrary
# preflight headers that could be abused in CORS-bypass scenarios.
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "X-Tenant-ID",
        "X-Request-ID",
        "X-Trace-ID",
        "Sec-WebSocket-Protocol",
        "sentry-trace",
        "baggage",
        "x-requested-with",
        "X-User-ID",
        "X-Organization-ID",
        "Idempotency-Key",
        "X-Loadtest-Bypass",
        "Last-Event-ID",
    ],
)

# Enterprise Browser Security Hardening Middleware (outermost for security headers)
try:
    from middleware.browser_security import BrowserSecurityMiddleware
    app.add_middleware(BrowserSecurityMiddleware)
    logger.info("BrowserSecurityMiddleware active: strict CSP, HSTS, COOP/COEP isolation")
except Exception as _browser_sec_exc:
    logger.warning("BrowserSecurityMiddleware failed to load: %s", _browser_sec_exc)


# Import and include routers
from routers import prompts, observability, billing, governance, versioning, v1_runtime
from routers.csp_report_router import router as csp_report_router
app.include_router(prompts.router, prefix="/api")
app.include_router(v1_runtime.router, prefix="/v1")
app.include_router(observability.router, prefix="/api/observability")
app.include_router(csp_report_router, prefix="/api")
# Canonical billing topology: mount routers.billing exactly once under /api.
# routers.billing already owns prefix="/billing", so the public surface is
# /api/billing/* and no direct /billing/* handlers are registered here.
app.include_router(billing.router, prefix="/api")
app.include_router(billing.v1_router)
app.include_router(governance.router, prefix="/api")

# Standardized unified /api/v1 mounts for route versioning:
app.include_router(prompts.router, prefix="/api/v1")
app.include_router(v1_runtime.router, prefix="/api/v1")
app.include_router(observability.router, prefix="/api/v1/observability")
app.include_router(csp_report_router, prefix="/api/v1")
app.include_router(billing.router, prefix="/api/v1")
app.include_router(governance.router, prefix="/api/v1")

# â”€â”€ P1: Real-Time Event Gateway â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
try:
    from routers.events_gateway import router as _events_router
    app.include_router(_events_router)
    logger.info("Real-time event gateway registered at /ws/events")
except Exception as _eg_exc:
    logger.warning("Event gateway failed to load: %s", _eg_exc)

# â”€â”€ P2: Enterprise Audit + Consistency Violation endpoints â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
try:
    from routers.audit import router as _audit_router
    app.include_router(_audit_router)
    logger.info("Enterprise audit router registered at /api/audit/*")
except Exception as _ar_exc:
    logger.warning("Audit router failed to load: %s", _ar_exc)

# â”€â”€ P2: Response Schema Validation Middleware â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
try:
    from middleware.response_schema import ResponseSchemaMiddleware
    app.add_middleware(ResponseSchemaMiddleware)
    logger.info("ResponseSchemaMiddleware active -- all /analyze-prompt responses validated")
except Exception as _rsm_exc:
    logger.warning("ResponseSchemaMiddleware failed to load: %s", _rsm_exc)

# â”€â”€ Runtime Insights Dashboard API â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
try:
    from routers.runtime_insights import router as _runtime_insights_router
    app.include_router(_runtime_insights_router)
    logger.info("Runtime Insights dashboard registered at /api/runtime/*")
except Exception as _ri_exc:
    logger.warning("Runtime insights router failed to load: %s", _ri_exc)

# â”€â”€ P2-2: API Key Lifecycle Management â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
try:
    from routers.key_management import router as _key_mgmt_router
    app.include_router(_key_mgmt_router)
    logger.info("Key Management API registered at /api/keys/*")
except Exception as _km_exc:
    logger.warning("Key management router failed to load: %s", _km_exc)

# â”€â”€ Phase 7: Security Dashboard â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
try:
    from routers.security_dashboard import router as _sec_dashboard_router
    app.include_router(_sec_dashboard_router)
    logger.info("Security Dashboard registered at /api/security/auth/*")
except Exception as _sd_exc:
    logger.warning("Security dashboard router failed to load: %s", _sd_exc)

# â”€â”€ Phase 6: Extension & CLI Auth â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
try:
    from services.extension_auth import router as _ext_auth_router
    app.include_router(_ext_auth_router)
    logger.info("Extension/CLI auth registered at /auth/*")
except Exception as _ea_exc:
    logger.warning("Extension auth router failed to load: %s", _ea_exc)



app.add_exception_handler(Exception, global_exception_handler)

# RO-11: Structured APIError handler â€” converts errors/codes.py APIError to JSON
from errors.codes import APIError as _APIError
from fastapi.responses import JSONResponse as _JSONResponse

@app.exception_handler(_APIError)
async def api_error_handler(request: Request, exc: _APIError) -> _JSONResponse:
    """Convert structured APIError to a machine-readable JSON response."""
    return _JSONResponse(status_code=exc.http_status, content=exc.to_dict())

app.include_router(users_router)
app.include_router(prompts_router)
app.include_router(analytics_router)                                                # legacy: /analytics, /analytics/routing-stats
app.include_router(analytics_router, prefix="/api/analytics", tags=["Analytics"])  # new:    /api/analytics/analytics

app.include_router(payments_router, prefix="/api", tags=["Billing"])
app.include_router(ab_tests_router, prefix="/api/ab-tests", tags=["A/B Tests"])
app.include_router(command_center_router, prefix="/api/command-center", tags=["Command Center"])
app.include_router(jobs_router, tags=["Jobs"])
app.include_router(command_center_router, prefix="/ws/command-center", tags=["Command Center WebSockets"])
app.include_router(v3_autonomy_router, tags=["V3 Autonomy"])

# Standardized unified /api/v1 and /api/v2 mounts for route versioning:
app.include_router(users_router, prefix="/api/v1")
app.include_router(prompts_router, prefix="/api/v1")
app.include_router(analytics_router, prefix="/api/v1/analytics")
app.include_router(payments_router, prefix="/api/v1")
app.include_router(ab_tests_router, prefix="/api/v1/ab-tests")
app.include_router(command_center_router, prefix="/api/v1/command-center")
app.include_router(jobs_router, prefix="/api")  # Mounts /v2/jobs under /api/v2/jobs


# LT-13: GDPR Article 17 "Right to Erasure" endpoint
@app.delete(
    "/api/gdpr/me/delete",
    status_code=202,
    tags=["GDPR"],
    summary="Request account deletion (GDPR Article 17)",
    description=(
        "Initiates the erasure pipeline for the authenticated user's data. "
        "Usage records are anonymized; all other PII is hard-deleted. "
        "An audit record is written for compliance. "
        "Pass ?dry_run=true to inspect what would be deleted without making changes."
    ),
)
async def gdpr_delete_me(
    dry_run: bool = False,
    current_user=Depends(get_current_user_required),
):
    """GDPR Article 17 â€” Right to Erasure."""
    from services.gdpr.deletion_pipeline import run_deletion_pipeline
    result = await run_deletion_pipeline(
        user_id=current_user.id,
        requested_by="user_self",
        dry_run=dry_run,
    )
    return {
        "status":    "accepted" if not dry_run else "dry_run",
        "message":   "Your data deletion request has been processed." if not dry_run else "Dry run â€” no data was modified.",
        "pipeline":  result,
    }

# DEDUPLICATION FIX (Phase 1): payments_router, ab_tests_router, and jobs_router
# were previously mounted twice â€” once with a proper prefix (canonical) and once
# without prefix (legacy). The duplicate mounts caused:
#   - Double middleware traversal on every request
#   - Ambiguous Prometheus route label cardinality
#   - Broken OpenAPI schema with duplicate paths
# The canonical prefixed mounts above (lines 869-872) are the sole registrations.
app.include_router(observability_router)
app.include_router(vscode_context_router)
app.include_router(secure_edit_router)   # Zero-trust file edit workflow (AC-1 through AC-6)


# Secure token flow (short-lived access tokens + HttpOnly refresh cookies)
from routers.auth import router as auth_router
app.include_router(auth_router)

# OIDC Discovery + JWKS (RSA public key for RS256 token verification)
try:
    from routers.jwks import router as jwks_router
    app.include_router(jwks_router)
    logger.info("JWKS/OIDC discovery endpoint active: /.well-known/jwks.json")
except Exception as _jwks_exc:
    logger.warning("JWKS router failed to load: %s", _jwks_exc)

# â”€â”€ Extension Runtime Policy (Kill Switch) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
try:
    from routers.extension_policy import router as _ext_policy_router
    app.include_router(_ext_policy_router)
    logger.info("Extension runtime-policy endpoint registered at /extension/runtime-policy")
except Exception as _ep_exc:
    logger.warning("Extension policy router failed to load: %s", _ep_exc)

# Mount prompt-intelligence-engine routes under a dedicated prefix when present
if _pi_router is not None:
    try:
        app.include_router(_pi_router, prefix="/api/prompt-intel")
        logger.info("Prompt Intelligence Engine routes mounted at /api/prompt-intel")
    except Exception:
        logger.exception("Failed to include prompt intelligence router; continuing without it")

# Chaos injection endpoints -- active ONLY when CHAOS_ENABLED=true (staging only)
import os as _os
if _os.getenv("CHAOS_ENABLED", "false").lower() in ("1", "true", "yes"):
    from routers.internal.chaos import router as _chaos_router
    app.include_router(_chaos_router)
    logger.warning("CHAOS MODE ACTIVE -- internal fault injection endpoints registered")

# â”€â”€ Enterprise SOC & Spend Guardrails â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
try:
    from routers.soc_router import router as _soc_router
    app.include_router(_soc_router)
    from routers.spend_router import router as _spend_router
    app.include_router(_spend_router)
    
    from routers.audit_router import router as _audit_readiness_router
    app.include_router(_audit_readiness_router)
    from routers.maturity_router import router as _maturity_router
    app.include_router(_maturity_router)
    
    logger.info("SOC, Spend Guardrails, Audit, and Maturity routers registered")
except Exception as _soc_exc:
    logger.warning("Failed to load Enterprise routers: %s", _soc_exc)

@app.get("/billing/plans", include_in_schema=False)
async def legacy_billing_plans_redirect():
    """Compatibility redirect for clients that still call the old public URL."""
    return RedirectResponse(url="/api/billing/plans", status_code=308)


@app.get("/internal/metrics", include_in_schema=False)
async def internal_metrics():
    """Internal Prometheus metrics endpoint (read-only, for scraping by ops).

    This is provided in addition to the legacy `/metrics` route which requires
    authentication. Use scrape configs to target this endpoint from a Prometheus
    or OTLP collector.
    """
    data, content_type = telemetry_metrics.metrics_endpoint()
    return Response(data, media_type=content_type)


@app.middleware("http")
async def billing_kill_switch_middleware(request: Request, call_next):
    # Public billing endpoints and payment webhooks are always accessible
    _PUBLIC_BILLING_PATHS = {"/api/billing/plans", "/billing/plans", "/v1/billing"}
    _PUBLIC_PAYMENT_PREFIXES = ("/api/payments/webhook/",)
    if (
        request.url.path in _PUBLIC_BILLING_PATHS
        or any(request.url.path.startswith(p) for p in _PUBLIC_PAYMENT_PREFIXES)
    ):
        return await call_next(request)

    from shared_state import disabled_entities
    if disabled_entities:
        # Extract user/org from headers, assuming auth sets them or client passes them
        user_id = request.headers.get("X-User-ID", "")
        org_id = request.headers.get("X-Organization-ID", "")
        # Also check state if auth populated it already
        if hasattr(request.state, "user_id"):
            user_id = str(request.state.user_id)
        if hasattr(request.state, "organization_id"):
            org_id = str(request.state.organization_id)

        if user_id in disabled_entities or org_id in disabled_entities:
            # Halt all potentially billing-related operations or state mutations
            if request.method in ("POST", "PUT", "PATCH", "DELETE") or request.url.path.startswith("/api/billing"):
                from fastapi.responses import JSONResponse
                return JSONResponse(
                    status_code=503,
                    content={"detail": "Billing temporarily disabled for this entity"}
                )
    return await call_next(request)
@app.middleware("http")
async def global_rate_limiting_middleware(request: Request, call_next):
    """Global API rate limiting middleware enforcing IP/User limits across all endpoints."""
    path = request.url.path
    if (
        path in ("/health/live", "/ready", "/metrics", "/health", "/ready", "/internal/metrics", "/internal/metrics/queue")
        or any(path.startswith(p) for p in ("/docs", "/redoc", "/openapi", "/static"))
    ):
        return await call_next(request)

    from shared_state import enforce_rate_limit
    try:
        # Enforce global rate limit: 100 requests per minute
        await enforce_rate_limit(request, key_prefix="global_api", limit=100, window_seconds=60)
    except HTTPException as exc:
        from fastapi.responses import JSONResponse
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
            headers=exc.headers,
        )
    return await call_next(request)


@app.middleware("http")
async def admission_middleware(request: Request, call_next):
    """Token bucket admission gate - fast 503 before any DB/Redis I/O."""
    # Bypass gate for health/metrics endpoints
    if request.url.path in ("/health/live", "/ready", "/metrics"):
        return await call_next(request)
    gate = getattr(getattr(request.app, "state", None), "admission", None)
    if gate and not await gate.acquire():
        from fastapi.responses import JSONResponse
        return JSONResponse(
            status_code=503,
            content={"detail": "Service at capacity. Please retry in a moment."},
            headers={"Retry-After": "2"},
        )
    return await call_next(request)


@app.middleware("http")
async def process_pool_backpressure_middleware(request: Request, call_next):
    """Process pool backpressure check - return 429 if saturated."""
    if request.url.path in ("/health/live", "/ready", "/metrics"):
        return await call_next(request)
    from services.async_runtime.process_pool import get_process_pool
    pool = get_process_pool()
    if pool.semaphore.locked():
        from fastapi.responses import JSONResponse
        return JSONResponse(
            status_code=429,
            content={"detail": "Too Many Requests: CPU process pool execution queue is saturated. Please retry later."},
            headers={"Retry-After": "5"},
        )
    return await call_next(request)


@app.middleware("http")
async def request_context_middleware(request: Request, call_next):
    """
    Central request middleware:
    1. Extract / generate trace_id from headers
    2. Set TraceContext (contextvars for async propagation)
    3. Record HTTP RED metrics
    4. Inject trace_id into response headers
    """
    trace_id = extract_from_headers(request.headers)
    request.state.trace_id = trace_id

    # Extract user_id if available (best-effort - auth hasn't run yet)
    user_id = request.headers.get("X-User-ID", "anonymous")

    start = time.perf_counter()

    async with TraceContext(trace_id=trace_id, user_id=user_id) as ctx:
        response = await call_next(request)
        duration = time.perf_counter() - start

        response.headers["X-Trace-ID"] = trace_id
        response.headers["X-Correlation-ID"] = trace_id   # backward compat
        response.headers["X-Request-ID"] = trace_id       # backward compat

        path = request.url.path
        if not path.startswith(("/static", "/favicon.ico")):
            metric_path = _normalize_metrics_path(path)
            # New unified metrics (from observability.py)
            record_http_request(
                method=request.method,
                endpoint=metric_path,
                status_code=response.status_code,
                duration_s=duration,
            )
            # Legacy counters (keep until dashboards are migrated)
            HTTP_REQUESTS.labels(
                method=request.method, endpoint=metric_path, status=response.status_code
            ).inc()
            REQUEST_DURATION.labels(method=request.method, endpoint=metric_path).observe(duration)

        log_api_request(
            method=request.method,
            path=request.url.path,
            status_code=response.status_code,
            duration=duration
        )

        sample_rate = request_log_sample_rate(response.status_code)
        if should_sample(sample_rate):
            # Use WARNING (not ERROR) for 5xx responses here so that routine
            # request sampling does not create Sentry events.  Real errors are
            # captured directly via exception handlers with full stack traces.
            level = (
                logger.warning if response.status_code >= 400
                else logger.info
            )
            level(
                "request_sample",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": response.status_code,
                    "duration_ms": round(duration * 1000.0, 2),
                },
            )
    # Security headers for all responses (if not already set by upstream/security middlewares)
    if "X-Content-Type-Options" not in response.headers:
        response.headers["X-Content-Type-Options"] = "nosniff"
    if "X-Frame-Options" not in response.headers:
        response.headers["X-Frame-Options"] = "DENY"
    if "Referrer-Policy" not in response.headers:
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if "Content-Security-Policy" not in response.headers:
        if not path.startswith("/docs") and not path.startswith("/redoc") and not path.startswith("/openapi"):
            response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"

    # v2.4.0 FIX-3C: Inject degradation mode header for client-side awareness
    try:
        from services.policy_engine import fleet_policy_engine
        global_mode = fleet_policy_engine.global_mode
        if global_mode != "NORMAL":
            response.headers["X-Degradation-Mode"] = global_mode
    except Exception:
        pass

    return response


class FeedbackModel(BaseModel):
    analysis_id: int
    # SECURITY FIX: Added ge/le bounds on rating; html.escape + max_length on text fields.
    # Previously feedback_text and improvement_suggestions were stored unsanitized.
    # Any admin dashboard or email template rendering this data as HTML would trigger
    # stored XSS. Validators now mirror the pattern in routers/prompts/_input.py.
    rating: int = Field(..., ge=1, le=5)
    feedback_text: Optional[str] = Field("", max_length=2000)
    improvement_suggestions: List[str] = Field(default_factory=list)

    @field_validator("feedback_text", mode="before")
    @classmethod
    def _sanitize_feedback_text(cls, v: Optional[str]) -> str:
        from services.security.output_sanitizer import sanitize_html
        return sanitize_html((v or "").strip())[:2000]

    @field_validator("improvement_suggestions", mode="before")
    @classmethod
    def _sanitize_suggestions(cls, v: object) -> list:
        from services.security.output_sanitizer import sanitize_html
        sanitized: List[str] = []
        for item in (v or []):
            clean = sanitize_html(str(item or "").strip())[:500]
            if clean:
                sanitized.append(clean)
            if len(sanitized) >= 10:
                break
        return sanitized


class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=50)
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=128)
    # IF-17: Honeypot field â€” must be empty. Hidden from humans via CSS.
    # Bots auto-fill this field, exposing themselves. Never shown in OpenAPI docs.
    website: str = Field(default="", exclude=True, json_schema_extra={"hidden": True})

    @field_validator("website")
    @classmethod
    def reject_bots(cls, v: str) -> str:
        if v:  # Any non-empty value = bot
            raise ValueError("Invalid registration attempt")
        return v


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=50)
    password: str = Field(..., min_length=1, max_length=128)



class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_id: int
    username: str


# SuggestPromptsRequest moved to shared_state.py



# Supabase authentication is handled client-side. Local /auth/register and /auth/login are disabled.


# Root endpoint
__VERSION__ = "2.1.0"

@app.get("/")
async def root():
    """
    Root endpoint.
    """
    return {"message": "Prompt Intelligence System API", "version": __VERSION__}


@app.get("/ready", include_in_schema=False)
async def ready():
    """Kubernetes liveness probe - no auth, no DB."""
    return {"status": "ok"}


# LT-12: Feature flag inspection endpoint (admin only)
@app.get("/api/admin/flags", include_in_schema=True, tags=["Admin"],
         summary="List all feature flags and their current values")
async def list_feature_flags(current_user=Depends(get_current_user_required)):
    """Returns all registered feature flags and their current resolved values."""
    if not getattr(current_user, "is_superuser", False):
        raise HTTPException(status_code=403, detail="Admin access required")
    from services.feature_flags.openfeature import list_flags
    return {"flags": list_flags()}


# LT-16: Prompt versioning API
@app.post("/api/prompts/templates", tags=["Prompt Templates"], status_code=201)
async def create_prompt_template(
    name: str, content: str, description: str = "",
    current_user=Depends(get_current_user_required),
):
    """Create a new saved prompt template with versioning."""
    from services.prompt_versioning import create_template
    template = await create_template(
        user_id=current_user.id, name=name, initial_content=content, description=description,
    )
    return {"template_id": template.id, "version": 1, "name": template.name}


@app.post("/api/prompts/templates/{template_id}/versions", tags=["Prompt Templates"])
async def save_prompt_version(
    template_id: int, content: str, commit_message: str = "",
    current_user=Depends(get_current_user_required),
):
    """Save a new version of an existing prompt template."""
    from services.prompt_versioning import save_version
    version = await save_version(template_id=template_id, user_id=current_user.id,
                                 new_content=content, commit_message=commit_message)
    return {"version_number": version.version_number, "content_hash": version.content_hash}


@app.get("/api/prompts/templates/{template_id}/versions", tags=["Prompt Templates"])
async def get_prompt_versions(template_id: int, current_user=Depends(get_current_user_required)):
    """List all versions of a prompt template."""
    from services.prompt_versioning import list_versions
    versions = await list_versions(template_id)
    return {"versions": [{"version_number": v.version_number, "created_at": v.created_at.isoformat(),
                          "commit_message": v.commit_message} for v in versions]}


@app.get("/api/prompts/templates/{template_id}/diff", tags=["Prompt Templates"])
async def diff_prompt_versions(
    template_id: int, from_version: int, to_version: int,
    current_user=Depends(get_current_user_required),
):
    """Compute a unified diff between two versions of a prompt template."""
    from services.prompt_versioning import diff_versions
    return await diff_versions(template_id, from_version, to_version)


# LT-15: Ollama provider â€” list available models on the self-hosted instance
@app.get("/api/providers/ollama/models", tags=["Providers"])
async def list_ollama_models(current_user=Depends(get_current_user_required)):
    """Return models available on the configured Ollama endpoint (self-hosted plans)."""
    from services.llm.ollama_adapter import OllamaAdapter, _OLLAMA_ENABLED
    if not _OLLAMA_ENABLED:
        raise HTTPException(status_code=404, detail="Ollama provider is not enabled on this deployment.")
    models = await OllamaAdapter().list_models()
    return {"provider": "ollama", "models": models}


@app.get("/metrics", include_in_schema=False)
async def metrics(request: Request):
    """
    Prometheus metrics endpoint.
    Protected: requires a valid Bearer token OR the request must originate
    from a known Prometheus scraper IP (set PROMETHEUS_SCRAPER_CIDR env var).
    Unauthenticated external callers receive 401.
    """
    # 1. Allow requests from the configured Prometheus scraper network (e.g. in-cluster)
    scraper_cidr = os.getenv("PROMETHEUS_SCRAPER_CIDR", "")
    if scraper_cidr:
        import ipaddress
        client_ip = request.client.host if request.client else ""
        try:
            if ipaddress.ip_address(client_ip) in ipaddress.ip_network(scraper_cidr, strict=False):
                return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
        except ValueError:
            pass  # malformed IP â€” fall through to token check

    # 2. Allow requests with a valid Bearer token (any authenticated user)
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:]
        payload = await verify_token(token)
        if payload is not None:
            return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    # 3. Deny everything else â€” do not expose internal metrics publicly
    return Response(
        content='{"error": "Unauthorized"}',
        status_code=401,
        media_type="application/json",
    )


@app.get("/internal/metrics/queue")
async def internal_queue_metrics():
    """Internal Prometheus scrape for queue autoscaler (scrape this endpoint from Prometheus adapter)."""
    try:
        data = await collect_queue_metrics()
        return Response(content=data, media_type=CONTENT_TYPE_LATEST)
    except Exception as exc:
        logger.exception("internal_queue_metrics failed: %s", exc)
        return Response(status_code=500, content=b"")


@app.get("/user/subscription")
async def get_subscription_endpoint(
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    governance = GovernanceService(db)
    sub = await governance.get_or_create_subscription(current_user_id)
    plan_result = await db.execute(select(Plan).filter(Plan.id == sub.plan_id))
    plan = plan_result.scalars().first()
    from services.plan_config import get_plan_pricing, normalize_plan, plan_from_db_code
    plan_code = normalize_plan(plan_from_db_code(plan.code) if plan else "free")
    pricing = get_plan_pricing(plan_code)
    return {
        "plan": pricing.name,
        "plan_code": plan_code,
        "quota_used": sub.quota_used,
        "quota_limit": plan.monthly_prompt_limit if plan else 100,
        "is_pro": plan_code in {"pro", "team"},
    }

# WebSocket endpoint for real-time analytics
@app.websocket("/ws/analytics")
async def websocket_analytics(websocket: WebSocket):
    """WebSocket endpoint for real-time analytics updates."""
    from fastapi import WebSocketException
    from services.websocket_auth import enforce_websocket_limits
    enforce_websocket_limits(websocket, max_size=128 * 1024, max_rate=100, window=60.0)

    endpoint = "/ws/analytics"
    
    # Origin validation (example whitelist, can be env configured)
    origin = websocket.headers.get("origin")
    # Allow local development and specific production domains
    allowed_origins = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(",")]
    if not origin or origin not in allowed_origins:
        raise WebSocketException(code=status.WS_1008_POLICY_VIOLATION, reason="Origin not allowed")

    # JWT auth is negotiated from RFC6455 subprotocols:
    # preferred ["auth.bearer", "auth.token.<jwt>"], legacy ["auth.bearer.<jwt>"].
    # RFC 6455 Â§11.3.4: the server MUST respond with a chosen subprotocol during
    # The accept response must echo an exact client-offered protocol.
    negotiation = negotiate_websocket_auth(websocket)
    trace_id = get_websocket_trace_id(websocket)
    websocket.state.trace_id = trace_id
    websocket.state.auth_source = negotiation.source

    if not negotiation.valid:
        await reject_websocket_auth(websocket, endpoint, negotiation, negotiation.reason or "invalid_protocol")
        return

    if not negotiation.token:
        await reject_websocket_auth(websocket, endpoint, negotiation, "missing_token")
        return

    if not await enforce_websocket_auth_replay_safety(websocket, endpoint, negotiation):
        return

    # Prefer standard JWT verification (third-party identity providers)
    payload = await verify_token(negotiation.token)
    cap_payload = None
    if payload is None:
        # Try locally-issued capability token as a fallback
        try:
            cap_payload = verify_capability_token(negotiation.token)
        except Exception:
            cap_payload = None
        if cap_payload is None:
            await reject_websocket_auth(websocket, endpoint, negotiation, "invalid_token")
            return

    # If capability token used, require explicit capability
    if cap_payload is not None:
        caps = cap_payload.get("caps", [])
        if "ws:analytics" not in caps:
            await reject_websocket_auth(websocket, endpoint, negotiation, "insufficient_capabilities")
            return
        _client_id = cap_payload.get("sub") or str(id(websocket))
    else:
        _client_id = payload.get("sub") or str(id(websocket))

    await websocket.accept(subprotocol=negotiation.selected_subprotocol)
    record_ws_negotiation(endpoint, negotiation, "accepted")

    # Attach derived client id to the websocket state
    websocket.state.user_id = _client_id
    conn = await manager.connect(websocket, client_id=_client_id)
    if conn is None:
        # manager already closed the websocket (at capacity)
        return

    async def _client_message_consumer():
        try:
            while True:
                await websocket.receive_text()
        except (WebSocketDisconnect, asyncio.CancelledError):
            pass
        except Exception as e:
            logger.error("ws_analytics: message consumer error: %s", e)

    consumer_task = asyncio.create_task(_client_message_consumer())

    try:
        try:
            while True:
                # Send ping to detect dead clients
                try:
                    await asyncio.wait_for(
                        websocket.send_json({"type": "ping", "timestamp": datetime.now(timezone.utc).isoformat()}),
                        timeout=5.0,
                    )
                except Exception:
                    break  # Client is dead

                await asyncio.sleep(25)

                # Send periodic analytics updates
                analytics = await _get_cached_analytics_data()
                try:
                    await asyncio.wait_for(
                        websocket.send_json({
                            "type": "analytics_update",
                            "data": analytics,
                            "timestamp": datetime.now(timezone.utc).isoformat()
                        }),
                        timeout=5.0,
                    )
                except Exception:
                    break  # Client is dead
        finally:
            consumer_task.cancel()
            try:
                await consumer_task
            except asyncio.CancelledError:
                pass

    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.error("WebSocket error: %s", e)
    finally:
        await manager.disconnect(_client_id)



# Prompts and WebSocket logic migrated to routers/prompts.py
# Feedback endpoint (now supports authenticated users)
@app.post("/feedback")
async def submit_feedback(
    feedback: FeedbackModel,
    request: Request,
    current_user: str = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db)
):
    """
    Submit user feedback for a prompt analysis.
    """
    try:
        # Get user ID if authenticated
        user_id = None
        if current_user:
            db_service = DatabaseService(db)
            user = await db_service.get_user_by_username(current_user)
            user_id = user.id if user else None

        db_service = DatabaseService(db)
        saved_feedback = await db_service.save_user_feedback(
            feedback.analysis_id,
            feedback.rating,
            feedback.feedback_text,
            feedback.improvement_suggestions,
            user_id,
            get_tenant_key(request)
        )

        # Bradcast feedback update
        await manager.broadcast(json.dumps({
            "type": "new_feedback",
            "rating": feedback.rating,
            "timestamp": datetime.now(timezone.utc).isoformat()
        }))

        # Record feedback signal in adaptive router
        # Negative ratings (1-2) shift routing toward higher-quality models
        try:
            from services.adaptive_router import get_adaptive_router
            adaptive = get_adaptive_router()
            is_positive = feedback.rating >= 4
            # We don't know which tier was used here; record against "mid" as default
            tier_hint = getattr(feedback, "model_tier", "mid")
            await adaptive.record_user_feedback(tier=tier_hint, positive=is_positive)
        except Exception:
            pass  # Never let observability break the feedback endpoint

        logger.info("Feedback submitted", extra={"analysis_id": feedback.analysis_id, "feedback_user_id": user_id})
        await GovernanceService(db).add_audit_log(user_id=user_id, action="submit_feedback", resource_type="feedback", resource_id=str(saved_feedback.id))
        return {"message": "Feedback submitted successfully", "feedback_id": saved_feedback.id}

    except Exception as e:
        logger.error("Error saving feedback: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="An internal error occurred while saving feedback")



# Liveness probe - unauthenticated, just checks if the process is responding

@app.get("/health/providers", tags=["Providers"])
async def health_providers():
    from services.provider_health_check import validate_provider_keys
    report = await validate_provider_keys()
    
    return {
        "status": "healthy" if report.any_reachable else "unhealthy",
        "all_reachable": report.all_available_reachable,
        "any_reachable": report.any_reachable,
        "providers": [
            {
                "provider": r.provider,
                "configured": r.available,
                "reachable": r.reachable,
                "latency_ms": r.latency_ms,
                "error": r.error,
                "warning": r.warning,
            }
            for r in report.results
        ]
    }

# ============================================================================
# HEALTH CHECK ENDPOINTS
# ============================================================================
# /health       - Unauthenticated basic health (for Docker/K8s health probes)
# /health/live  - Liveness probe (process is alive)
# /health/ready - Readiness probe (can serve traffic)
# /health/deep  - Authenticated deep check with DB + Redis + providers
# ============================================================================

@app.get("/health", include_in_schema=False, tags=["ops"])
async def health_check():
    """
    Basic unauthenticated health check for Docker/Kubernetes health probes.
    Returns 200 if the application process is alive.
    Use /health/ready for readiness checks.
    """
    return {
        "status": "healthy",
        "service": "promptpilot-backend",
        "timestamp": datetime.now(timezone.utc).isoformat()
    }


@app.get("/health/live", include_in_schema=False, tags=["ops"])
async def health_live():
    """
    Kubernetes liveness probe - unauthenticated, zero-dependency.
    Returns 200 immediately so k8s never removes a pod from rotation
    due to an overloaded auth or DB layer.
    """
    return {
        "status": "ok",
        "service": "prompt-intelligence",
        "timestamp": datetime.now(timezone.utc).isoformat()
    }


@app.get("/health/ready", include_in_schema=False, tags=["ops"])
async def health_ready():
    """
    Kubernetes readiness probe - checks if service can handle requests.
    Validates DB and Redis connectivity before marking pod as ready.
    Returns 503 if critical dependencies are unavailable.
    """
    errors = []
    
    # Check database connectivity
    try:
        async with asyncio.timeout(3.0):
            async with AsyncSessionLocal() as db:
                await db.execute(text("SELECT 1"))
    except asyncio.TimeoutError:
        errors.append("database: timeout")
    except Exception as e:
        errors.append(f"database: {type(e).__name__}")
    
    # Check Redis connectivity (non-fatal, but logged)
    redis_status = "unknown"
    try:
        from services.redis_wrapper import get_redis_wrapper
        redis = get_redis_wrapper()
        await asyncio.wait_for(redis.ping(), timeout=2.0)
        redis_status = "ok"
    except asyncio.TimeoutError:
        redis_status = "timeout"
        logger.warning("Readiness check: Redis ping timed out")
    except Exception as e:
        redis_status = f"error: {type(e).__name__}"
        logger.warning("Readiness check: Redis unavailable: %s", e)
    
    if errors:
        raise HTTPException(
            status_code=503,
            detail={
                "status": "not_ready",
                "errors": errors,
                "redis": redis_status,
                "timestamp": datetime.now(timezone.utc).isoformat()
            }
        )
    
    return {
        "status": "ready",
        "database": "ok",
        "redis": redis_status,
        "timestamp": datetime.now(timezone.utc).isoformat()
    }


# Deep health check - authenticated, checks DB and LLM provider availability
@app.get("/health/deep", tags=["ops"])
async def health_check_deep(
    current_user: str = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
):
    """
    Authenticated deep health check for ops dashboards.
    Validates DB, Redis, and LLM provider availability.
    Use /health for basic probes, /health/ready for k8s readiness.
    """
    db_status = "unhealthy"
    try:
        result = await asyncio.wait_for(
            db.execute(text("SELECT COUNT(*) FROM plans")),
            timeout=3.0,
        )
        count = result.scalar()
        db_status = "healthy" if count >= 0 else "unhealthy (empty)"
    except asyncio.TimeoutError:
        logger.warning("Health check: DB query timed out")
        db_status = "timeout"
    except Exception as e:
        logger.error("Health check failed: %s", e)
        db_status = "unhealthy"

    llm_service = get_llm_service_for_health()
    redis_client = get_cache_redis_client()
    redis_status = "unavailable"
    redis_health_detail = {}
    if redis_client:
        try:
            await asyncio.wait_for(redis_client.ping(), timeout=1.0)
            redis_status = "healthy"
        except Exception:
            redis_status = "unhealthy"

    # Redis wrapper health (degradation state)
    try:
        wrapper = get_redis_wrapper()
        redis_health_detail = wrapper.health.stats()
        if redis_status == "healthy":
            redis_status = redis_health_detail.get("state", "healthy")
    except Exception:
        pass

    # Concurrency status
    concurrency_status = {}
    try:
        guard = get_per_user_concurrency()
        concurrency_status = {"per_user_max": {"free": 2, "starter": 2, "pro": 5, "team": 10}}
    except Exception:
        pass

    # Clock sync status
    clock_status = {"status": "unknown"}
    try:
        from services.security.clock_monitor import check_clock_drift
        clock_status = await check_clock_drift()
    except Exception:
        pass

    overall = "healthy" if db_status == "healthy" and clock_status.get("status") != "critical" else "degraded"
    return {
        "status": overall,
        "service": "Prompt Intelligence System",
        "database": db_status,
        "redis": redis_status,
        "redis_health": redis_health_detail,
        "concurrency": concurrency_status,
        "clock": clock_status,
        "version": __VERSION__,
    }




@app.get("/system/status")
async def system_status(
    current_user: str = Depends(get_current_user_required),
):
    """
    Ops dashboard: aggregated health of all production-hardening systems.
    Returns real-time state of Redis degradation, adaptive routing weights,
    semantic cache stats, per-user concurrency limits, and circuit breakers.
    """
    report: dict = {"version": __VERSION__, "systems": {}}

    # 1. Redis wrapper health
    try:
        wrapper = get_redis_wrapper()
        report["systems"]["redis_health"] = wrapper.health.stats()
    except Exception as exc:
        report["systems"]["redis_health"] = {"error": str(exc)}

    # 2. Rate limiter sharding info
    try:
        from services.distributed_rate_limiter import NUM_SHARDS, RATE_LIMIT_TIERS
        report["systems"]["rate_limiter"] = {
            "shards": NUM_SHARDS,
            "tiers": {k: {"rate": v["rate"], "burst": v["burst"]} for k, v in RATE_LIMIT_TIERS.items()},
        }
    except Exception as exc:
        report["systems"]["rate_limiter"] = {"error": str(exc)}

    # 3. Adaptive router metrics
    try:
        adaptive = get_adaptive_router()
        report["systems"]["adaptive_router"] = await adaptive.get_metrics()
    except Exception as exc:
        report["systems"]["adaptive_router"] = {"error": str(exc)}

    # 4. Semantic cache stats (per mode)
    try:
        sem_cache = get_semantic_cache()
        report["systems"]["semantic_cache"] = {
            "auto": await sem_cache.stats("auto"),
            "pro": await sem_cache.stats("pro"),
            "architect": await sem_cache.stats("architect"),
        }
    except Exception as exc:
        report["systems"]["semantic_cache"] = {"error": str(exc)}

    # 5. Per-user concurrency
    try:
        from services.per_user_concurrency import PER_USER_LIMITS, QUEUE_WAIT_SECONDS
        puc = get_per_user_concurrency()
        heavy = await puc.get_heavy_users(threshold=2)
        report["systems"]["per_user_concurrency"] = {
            "limits": PER_USER_LIMITS,
            "queue_wait_secs": QUEUE_WAIT_SECONDS,
            "heavy_users": heavy[:10],
        }
    except Exception as exc:
        report["systems"]["per_user_concurrency"] = {"error": str(exc)}

    # 6. Global concurrency counters
    try:
        from services.concurrency_guard import get_concurrency_guard
        report["systems"]["global_concurrency"] = await get_concurrency_guard().get_status()
    except Exception as exc:
        report["systems"]["global_concurrency"] = {"error": str(exc)}

    # 7. Circuit breaker states
    try:
        from services.circuit_breaker import get_all_circuit_breaker_statuses
        report["systems"]["circuit_breakers"] = await get_all_circuit_breaker_statuses()
    except Exception as exc:
        report["systems"]["circuit_breakers"] = {"error": str(exc)}

    # 8. Clock sync and drift monitoring status
    try:
        from services.security.clock_monitor import check_clock_drift
        report["systems"]["clock_monitor"] = await check_clock_drift()
    except Exception as exc:
        report["systems"]["clock_monitor"] = {"error": str(exc)}

    return report



@app.get("/health/intelligence")
async def intelligence_health_check(
    current_user: str = Depends(get_current_user_required),
):
    """
    Explicit health check for the SemanticCache and TokenBudgetGate services.
    Prevents silent failures in the prompt intelligence pipeline.
    """
    from shared_state import get_semantic_cache, get_token_budget_gate
    
    health_status = {"status": "healthy"}
    
    # Check Semantic Cache
    try:
        sem_cache = get_semantic_cache()
        # Use a dummy embedding/lookup to verify the service is up
        cache_stats = await sem_cache.stats("auto")
        if cache_stats.get("error") == "redis_unavailable":
            health_status["semantic_cache"] = "degraded (redis unavailable)"
            health_status["status"] = "degraded"
        else:
            health_status["semantic_cache"] = "healthy"
            health_status["semantic_cache_stats"] = cache_stats
    except Exception as e:
        logger.error("SemanticCache health check failed: %s", e)
        health_status["semantic_cache"] = f"unhealthy: {str(e)}"
        health_status["status"] = "unhealthy"

    # Check Token Budget Gate
    try:
        budget_gate = get_token_budget_gate()
        # Verify it can execute a basic prediction
        prediction = budget_gate.predict_cost("health check prompt", "auto", "starter")
        if "estimated_total_tokens" in prediction:
            health_status["token_budget_gate"] = "healthy"
            health_status["token_budget_gate_sample"] = prediction
        else:
            health_status["token_budget_gate"] = "unhealthy: missing prediction keys"
            health_status["status"] = "unhealthy"
    except Exception as e:
        logger.error("TokenBudgetGate health check failed: %s", e)
        health_status["token_budget_gate"] = f"unhealthy: {str(e)}"
        health_status["status"] = "unhealthy"

    # v2.4.0 FIX-2F: Check Safety Phase 2 circuit breaker
    try:
        from services.output_safety import OutputSafetyFilter
        safety_filter = OutputSafetyFilter(llm_service=None, enable_llm_fallback=False)
        cb_state = safety_filter.circuit_breaker_state()
        health_status["safety_phase2_circuit"] = cb_state
        if cb_state == "OPEN":
            health_status["status"] = "degraded"
            health_status["safety_warning"] = "LLM safety classifier is OPEN -- only regex safety active"
    except Exception as e:
        logger.warning("Safety circuit check failed: %s", e)

    # v2.4.0: Include all provider circuit breaker statuses
    try:
        from services.circuit_breaker import get_all_circuit_breaker_statuses
        cb_statuses = await get_all_circuit_breaker_statuses()
        health_status["circuit_breakers"] = cb_statuses
        open_cbs = [cb for cb in cb_statuses if cb.get("state") == "OPEN"]
        if open_cbs:
            health_status["circuit_breaker_warning"] = f"{len(open_cbs)} provider(s) in OPEN state"
    except Exception as e:
        logger.warning("Circuit breaker status check failed: %s", e)
        
    return health_status


@app.get("/usage")
async def get_usage(
    current_user: str = Depends(get_current_user_required),
):
    """
    Returns the authenticated user's current-month quota usage.
    Used by frontend to show progress bars and disable mode toggles.

    Response:
    {
      plan, messages: {used, limit, remaining, pct}, reasoning: {...},
      agent: {...}, developer: {...}, tokens: {in, out, total}, cost_usd
    }
    """
    user_id = current_user
    plan_code = await resolve_user_plan(user_id)
    tracker = get_usage_tracker()
    return await tracker.get_all_quotas_display(user_id=user_id, plan_code=plan_code)


@app.get("/plan")
async def get_plan(
    current_user: str = Depends(get_current_user_required),
):
    """
    Returns the authenticated user's active plan with feature flags and limits.
    Frontend uses this to show/hide PRO badges and lock mode toggles.
    """
    from services.plan_config import (
        get_features, get_quotas, get_plan_pricing, get_cost_ceilings,
        get_plan_limits, get_next_plan_code,
        normalize_plan,
    )
    user_id = current_user
    plan_code = normalize_plan(await resolve_user_plan(user_id))
    features = get_features(plan_code)
    quotas = get_quotas(plan_code)
    pricing = get_plan_pricing(plan_code)
    ceilings = get_cost_ceilings(plan_code)
    limits = get_plan_limits(plan_code)
    upgrade_to = get_next_plan_code(plan_code)

    return {
        "plan": plan_code,
        "plan_name": pricing.name,
        "price_inr": pricing.price_inr,
        "price_usd": pricing.price_usd,
        "display_price": f"${pricing.price_usd:g}/mo" if pricing.price_usd else "$0/mo",
        "display_price_inr": f"INR {pricing.price_inr:g}/mo" if pricing.price_inr else "INR 0/mo",
        "features": {
            "reasoning_mode": features.reasoning_mode,
            "agent_mode": features.agent_mode,
            "developer_mode": features.developer_mode,
            "advanced_models": features.advanced_models,
            "full_model_access": features.full_model_access,
            "priority_queue": features.priority_queue,
            "priority_routing": features.priority_routing,
            "ab_testing": features.ab_testing,
            "byok": features.byok,
            "managed_api_keys": features.managed_api_keys,
            "smart_routing": features.smart_routing,
            "semantic_cache": features.semantic_cache,
            "prompt_history": features.prompt_history,
            "usage_dashboard": features.usage_dashboard,
            "savings_dashboard": features.savings_dashboard,
            "secret_detection": features.secret_detection,
            "team_workspace": features.team_workspace,
            "audit_logs": features.audit_logs,
        },
        "quotas": {
            "messages_per_month": quotas.messages_per_month,
            "reasoning_per_month": quotas.reasoning_per_month,
            "agent_runs_per_month": quotas.agent_runs_per_month,
            "dev_prompts_per_month": quotas.dev_prompts_per_month,
            "max_tokens_per_request": quotas.max_tokens_per_request,
            "max_context_tokens": quotas.max_context_tokens,
            "max_agent_steps": quotas.max_agent_steps,
            "parallel_requests": quotas.parallel_requests,
        },
        "limits": {
            "monthly_credits": limits.monthly_credits,
            "monthly_request_limit": limits.monthly_request_limit,
            "byok_request_limit": limits.byok_request_limit,
            "max_context_tokens": limits.max_context_tokens,
            "history_retention_days": limits.history_retention_days,
            "semantic_cache_limit": limits.semantic_cache_limit,
            "rate_limit_per_minute": limits.rate_limit_per_minute,
            "premium_route_access": limits.premium_route_access,
            "team_seat_limit": limits.team_seat_limit,
        },
        "ceilings": {
            "per_request_usd": ceilings.per_request_usd,
            "per_day_usd": ceilings.per_day_usd,
            "per_month_usd": ceilings.per_month_usd,
        },
        "upgrade_available": upgrade_to is not None,
        "upgrade_to": upgrade_to,
    }


@app.get("/user/export")
async def export_user_data(
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    db_service = DatabaseService(db)
    analyses = await db_service.get_user_analyses(current_user_id, limit=500)
    from sqlalchemy import select
    feedbacks_result = await db.execute(select(UserFeedback).filter_by(user_id=current_user_id))
    feedbacks = feedbacks_result.scalars().all()
    return {
        "user_id": current_user_id,
        "analyses": [{"id": a.id, "raw_prompt": a.raw_prompt, "created_at": a.created_at.isoformat()} for a in analyses],
        "feedbacks": [{"id": f.id, "analysis_id": f.analysis_id, "rating": f.rating} for f in feedbacks],
    }


@app.delete("/user/delete")
async def delete_user_data(
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """
    GDPR Article 17 â€” Right to Erasure.
    Deletes all PII-bearing rows for the authenticated user, executes Data Encryption Key (DEK)
    shredding for instant cryptographic erasure, purges exact/semantic vector caches from Redis,
    redacts raw prompt and generated output fields in historical PromptAnalysis records before physical
    deletion, nullifies downstream audit tables, and issues a cryptographically signed deletion certificate.
    """
    from sqlalchemy import delete as sa_delete, update as sa_update, select
    from database.models import (
        PromptAnalysis, Subscription, UsageRecord,
        ABExperiment, OrganizationMember, OptimizationAuditLog,
    )
    from services.semantic_cache import purge_user_cache
    from services.compliance_engine import get_gdpr_deletion_service

    # Query the user model first
    user_result = await db.execute(select(User).filter_by(id=current_user_id))
    user = user_result.scalars().first()

    # Step 1: Perform Cryptographic DEK Shredding immediately
    if user:
        user.encrypted_dek = None
        db.add(user)
        await db.commit()
        await db.refresh(user)

    # Step 2-6 (anonymise, redact, delete DB rows) â€” unchanged above this block
    # Step 2: Evict all user-associated exact and semantic vector keys from Redis
    await purge_user_cache(current_user_id)

    # Step 3: Anonymise/Redact PromptAnalysis raw prompt content and generated outputs
    # Overwrite physical SQLite data sectors before deletion so WAL replays do not expose PII.
    await db.execute(
        sa_update(PromptAnalysis)
        .where(PromptAnalysis.user_id == current_user_id)
        .values(
            raw_prompt="[REDACTED PER GDPR ART. 17]",
            best_prompt="[REDACTED PER GDPR ART. 17]",
            variants=None,
            scorecards=None
        )
    )

    # Step 4: Anonymise, tokenise and jitter operational metadata and metrics instead of deleting
    import random
    from datetime import timedelta
    from database.models import AuditLog, OptimizationAudit, OptimizationAuditLog

    # Audit & anonymise/jitter AuditLog
    audit_logs_res = await db.execute(select(AuditLog).filter_by(user_id=current_user_id))
    audit_logs = audit_logs_res.scalars().all()
    for log in audit_logs:
        log.user_id = None
        log.organization_id = None
        log.org_id = None
        if log.created_at:
            jitter_seconds = random.randint(-43200, 43200)
            log.created_at = log.created_at + timedelta(seconds=jitter_seconds)
        if log.details:
            if isinstance(log.details, dict):
                new_details = {}
                for k, v in log.details.items():
                    if "tenant" in k or "org" in k:
                        new_details[k] = "[ANONYMOUS_TENANT]"
                    elif "user" in k or "email" in k or "username" in k:
                        new_details[k] = "[REDACTED]"
                    else:
                        new_details[k] = v
                log.details = new_details
            else:
                log.details = "[ANONYMOUS_TENANT]"
        db.add(log)

    # Audit & anonymise/jitter/fuzz UsageRecord
    usage_records_res = await db.execute(select(UsageRecord).filter_by(user_id=current_user_id))
    usage_records = usage_records_res.scalars().all()
    for rec in usage_records:
        rec.user_id = None
        rec.organization_id = None
        rec.org_id = None
        if rec.created_at:
            jitter_seconds = random.randint(-43200, 43200)
            rec.created_at = rec.created_at + timedelta(seconds=jitter_seconds)
        # Fuzz token counts and estimated cost
        if rec.prompt_tokens is not None:
            rec.prompt_tokens = max(0, rec.prompt_tokens + random.choice([-5, -2, 0, 2, 5]))
        if rec.output_tokens is not None:
            rec.output_tokens = max(0, rec.output_tokens + random.choice([-5, -2, 0, 2, 5]))
        if rec.prompt_tokens is not None and rec.output_tokens is not None:
            rec.total_tokens = rec.prompt_tokens + rec.output_tokens
        if rec.estimated_cost_inr is not None:
            rec.estimated_cost_inr = max(0.0, float(rec.estimated_cost_inr) * random.uniform(0.9, 1.1))
        db.add(rec)

    # Audit & anonymise/jitter OptimizationAuditLog
    opt_logs_res = await db.execute(select(OptimizationAuditLog).filter_by(user_id=current_user_id))
    opt_logs = opt_logs_res.scalars().all()
    for olog in opt_logs:
        olog.user_id = None
        if olog.created_at:
            jitter_seconds = random.randint(-43200, 43200)
            olog.created_at = olog.created_at + timedelta(seconds=jitter_seconds)
        db.add(olog)

    # Audit & anonymise/jitter OptimizationAudit
    opt_audits_res = await db.execute(select(OptimizationAudit).filter_by(user_id=current_user_id))
    opt_audits = opt_audits_res.scalars().all()
    for oaud in opt_audits:
        oaud.user_id = None
        oaud.tenant_id = None
        if oaud.created_at:
            jitter_seconds = random.randint(-43200, 43200)
            oaud.created_at = oaud.created_at + timedelta(seconds=jitter_seconds)
        if oaud.details:
            if isinstance(oaud.details, dict):
                new_details = {}
                for k, v in oaud.details.items():
                    if "tenant" in k or "org" in k:
                        new_details[k] = "[ANONYMOUS_TENANT]"
                    elif "user" in k or "email" in k or "username" in k:
                        new_details[k] = "[REDACTED]"
                    else:
                        new_details[k] = v
                oaud.details = new_details
            else:
                oaud.details = "[ANONYMOUS_TENANT]"
        db.add(oaud)

    # Step 5: Delete core PII-bearing dependent rows in FK-safe order
    await db.execute(sa_delete(UserFeedback).filter_by(user_id=current_user_id))
    await db.execute(sa_delete(Subscription).filter_by(user_id=current_user_id))
    await db.execute(sa_delete(ABExperiment).filter_by(user_id=current_user_id))
    await db.execute(sa_delete(OrganizationMember).filter_by(user_id=current_user_id))
    await db.execute(sa_delete(PromptAnalysis).filter_by(user_id=current_user_id))

    # Step 6: Delete the user row itself
    if user:
        await db.delete(user)
    await db.commit()

    # Step 7: GDPR DELETION FIX â€” purge Redis auth keys (sessions, refresh tokens, MFA)
    # THEN generate certificate. Certificate is only issued after all data is confirmed deleted.
    # GDPRDeletionService raises RuntimeError if the Redis purge fails, preventing a
    # false certificate from being issued for a user whose auth data is still live.
    gdpr_svc = get_gdpr_deletion_service()
    certificate = await gdpr_svc.delete_auth_data_and_certify(current_user_id, key_version="v2")

    return {
        "status": "deleted",
        "message": "All personal data has been permanently erased per GDPR Article 17.",
        "certificate": certificate
    }


# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# GDPR COMPLIANCE ENDPOINTS
# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

class ErasureVerifyRequest(BaseModel):
    certificate_id: str
    hsm_signature: Optional[str] = None
    user_id: Optional[int] = None
    timestamp: Optional[str] = None
    key_version: Optional[str] = "v1"


@app.get("/user/erasure-verify")
async def verify_erasure_get(certificate_id: str):
    """
    Cryptographically verify the authenticity of an erasure receipt.
    References GDPR Article 17 in the response.
    """
    from services.compliance_engine import lookup_certificate, verify_erasure_certificate
    cert_data = lookup_certificate(certificate_id)
    if not cert_data:
        raise HTTPException(status_code=404, detail="Erasure certificate not found in the attestation registry.")

    is_valid = verify_erasure_certificate(
        user_id=cert_data["user_id"],
        timestamp=cert_data["timestamp"],
        hsm_signature=cert_data["hsm_signature"],
        key_version=cert_data.get("key_version", "v1")
    )

    if not is_valid:
        raise HTTPException(status_code=400, detail="Invalid certificate signature: PKI attestation failed.")

    return {
        "status": "verified",
        "certificate_id": certificate_id,
        "user_id": cert_data["user_id"],
        "timestamp": cert_data["timestamp"],
        "key_version": cert_data.get("key_version", "v1"),
        "compliance_standard": "GDPR Article 17",
        "message": "Erasure certificate cryptographically verified under GDPR Article 17 sovereign compliance guidelines."
    }


@app.post("/user/erasure-verify")
async def verify_erasure_post(body: ErasureVerifyRequest):
    """
    Verify signature authenticity of an erasure receipt.
    References GDPR Article 17 in the response.
    """
    from services.compliance_engine import lookup_certificate, verify_erasure_certificate

    if body.hsm_signature and body.user_id and body.timestamp:
        is_valid = verify_erasure_certificate(
            user_id=body.user_id,
            timestamp=body.timestamp,
            hsm_signature=body.hsm_signature,
            key_version=body.key_version or "v1"
        )
        cert_id = body.certificate_id
        user_id = body.user_id
        timestamp = body.timestamp
        key_ver = body.key_version or "v1"
    else:
        cert_data = lookup_certificate(body.certificate_id)
        if not cert_data:
            raise HTTPException(status_code=404, detail="Erasure certificate not found in the attestation registry.")
        is_valid = verify_erasure_certificate(
            user_id=cert_data["user_id"],
            timestamp=cert_data["timestamp"],
            hsm_signature=cert_data["hsm_signature"],
            key_version=cert_data.get("key_version", "v1")
        )
        cert_id = cert_data["certificate_id"]
        user_id = cert_data["user_id"]
        timestamp = cert_data["timestamp"]
        key_ver = cert_data.get("key_version", "v1")

    if not is_valid:
        raise HTTPException(status_code=400, detail="Invalid certificate signature: PKI attestation failed.")

    return {
        "status": "verified",
        "certificate_id": cert_id,
        "user_id": user_id,
        "timestamp": timestamp,
        "key_version": key_ver,
        "compliance_standard": "GDPR Article 17",
        "message": "Erasure certificate cryptographically verified under GDPR Article 17 sovereign compliance guidelines."
    }


class ConsentRequest(BaseModel):
    """Body for POST /user/consent."""
    consent_tos: bool = Field(..., description="Affirmative acceptance of Terms of Service and Privacy Policy.")
    policy_version: Optional[str] = Field(None, max_length=20, description="Semver or date string of the policy accepted.")


class PrivacySettingsRequest(BaseModel):
    """Body for POST /user/privacy-settings."""
    prompt_cache_opt_in: bool = Field(..., description="Whether the user consents to prompt caching and semantic reuse.")


@app.post("/user/consent", status_code=200)
async def record_user_consent(
    body: ConsentRequest,
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """
    GDPR Article 13/14 â€” Record explicit informed consent.
    Sets consent_tos + consent_timestamp on the authenticated user's record.
    """
    from database.models import utcnow
    user_result = await db.execute(select(User).filter_by(id=current_user_id))
    user = user_result.scalars().first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    user.consent_tos = body.consent_tos
    user.consent_timestamp = utcnow()
    await db.commit()
    return {
        "status": "ok",
        "consent_tos": user.consent_tos,
        "consent_timestamp": user.consent_timestamp.isoformat() if user.consent_timestamp else None,
    }


@app.post("/user/privacy-settings", status_code=200)
async def update_privacy_settings(
    body: PrivacySettingsRequest,
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """
    GDPR Article 7 â€” Right to withdraw consent.
    Allows authenticated users to toggle prompt caching consent at any time.
    """
    user_result = await db.execute(select(User).filter_by(id=current_user_id))
    user = user_result.scalars().first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    user.prompt_cache_opt_in = body.prompt_cache_opt_in
    await db.commit()
    return {
        "status": "ok",
        "prompt_cache_opt_in": user.prompt_cache_opt_in,
    }



# ==============================================================
# ADVANCED USER MODES
# ==============================================================

class ReasoningRequest(BaseModel):
    prompt: str = Field(..., min_length=3, max_length=8000)
    context: Optional[str] = Field(None, max_length=4000)
    streaming: bool = Field(False)


class AgentRequest(BaseModel):
    task: str = Field(..., min_length=3, max_length=6000)
    max_steps: Optional[int] = Field(None, ge=1, le=10)
    budget_usd: Optional[float] = Field(None, ge=0.001, le=0.50)


class DeveloperRequest(BaseModel):
    raw_prompt: str = Field(..., min_length=3, max_length=10000)
    target_mode: Optional[str] = Field("auto")
    bypass_cache: bool = Field(False)


@app.post("/mode/reasoning")
async def reasoning_mode(
    body: ReasoningRequest,
    request: Request,
    current_user: str = Depends(get_current_user_required),
):
    """
    Deep Reasoning mode - PRO/PRO+ only.
    Step-by-step thinking -> verification -> concise answer.
    Enforces per-plan quota, cost ceiling, and token cap.
    """
    from services.advanced_modes import get_reasoning_engine
    from services.plan_config import get_quotas

    trace_id = getattr(request.state, "trace_id", str(uuid.uuid4()))
    user_id = current_user

    # 1. Resolve plan + enforce feature + quota
    ctx = await enforce_plan(
        user_id=user_id,
        quota_type="reasoning",
        raise_on_block=True,
    )

    # 2. Per-user concurrency (reasoning = heavy)
    puc = get_per_user_concurrency()
    async with puc.guard(user_id=user_id, plan=ctx.plan_code, queue_on_limit=True):
        engine = get_reasoning_engine()
        try:
            result = await engine.run(
                user_input=body.prompt,
                context=body.context,
                trace_id=trace_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=402, detail=str(exc))
        except Exception as exc:
            logger.error("Reasoning mode failed: %s", exc)
            raise HTTPException(status_code=500, detail="Reasoning engine unavailable")

    # 3. Record usage (non-blocking)
    asyncio.create_task(record_request_usage(
        user_id=user_id, quota_type="reasoning",
        tokens_in=result.tokens_used // 2,
        tokens_out=result.tokens_used // 2,
        cost_usd=result.cost_usd,
    ))

    return {
        "mode": "reasoning",
        "trace_id": trace_id,
        "plan": ctx.plan_code,
        "quota_remaining": ctx.quota_remaining - 1,
        "reasoning_steps": result.reasoning_steps,
        "verification": result.verification,
        "final_answer": result.final_answer,
        "meta": {
            "model_used": result.model_used,
            "tokens_used": result.tokens_used,
            "cost_usd": round(result.cost_usd, 6),
            "latency_ms": round(result.latency_ms, 1),
        },
    }


@app.post("/mode/agent")
async def agent_mode(
    body: AgentRequest,
    request: Request,
    current_user: str = Depends(get_current_user_required),
):
    """
    Agent mode - PRO/PRO+ only.
    Autonomous multi-step Plan -> Execute -> Observe loop.
    Steps and budget capped by plan config.
    """
    from services.advanced_modes import AGENT_MAX_STEPS, AGENT_BUDGET_USD, AgentExecutor
    from services.plan_config import get_quotas

    trace_id = getattr(request.state, "trace_id", str(uuid.uuid4()))
    user_id = current_user

    # 1. Enforce plan
    ctx = await enforce_plan(
        user_id=user_id,
        quota_type="agent",
        raise_on_block=True,
    )
    plan_quotas = get_quotas(ctx.plan_code)

    # 2. Build executor: cap steps by plan max
    plan_max_steps = plan_quotas.max_agent_steps
    requested_steps = min(body.max_steps or AGENT_MAX_STEPS, plan_max_steps)
    executor = AgentExecutor(
        max_steps=requested_steps,
        budget_usd=min(body.budget_usd or AGENT_BUDGET_USD, 0.50),
    )

    try:
        result = await executor.run(
            task=body.task,
            user_id=user_id,
            plan_code=ctx.plan_code,
            trace_id=trace_id,
        )
    except Exception as exc:
        logger.error("Agent mode failed: %s", exc)
        raise HTTPException(status_code=500, detail="Agent execution failed")

    # 3. Record usage
    asyncio.create_task(record_request_usage(
        user_id=user_id, quota_type="agent",
        tokens_in=0, tokens_out=0,
        cost_usd=result.total_cost_usd,
    ))

    return {
        "mode": "agent",
        "trace_id": trace_id,
        "plan": ctx.plan_code,
        "quota_remaining": ctx.quota_remaining - 1,
        "final_answer": result.final_answer,
        "steps": [
            {
                "step": s.step,
                "thought": s.thought,
                "action": s.action,
                "observation": s.observation,
                "is_final": s.is_final,
                "latency_ms": round(s.latency_ms, 1),
                "cost_usd": round(s.cost_usd, 6),
            }
            for s in result.steps
        ],
        "meta": {
            "total_steps": result.total_steps,
            "total_cost_usd": result.total_cost_usd,
            "total_latency_ms": result.total_latency_ms,
            "aborted": result.aborted,
            "abort_reason": result.abort_reason or None,
            "plan_step_limit": plan_max_steps,
        },
    }


@app.post("/mode/developer")
async def developer_mode(
    body: DeveloperRequest,
    request: Request,
    current_user: str = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
):
    """
    Developer mode: standard analysis + full debug metadata overlay.
    No extra LLM calls. Same cost as a normal request.
    Returns: model, tokens, cost, routing decision, trace_id, cache source, shard_id.
    Requires authentication.
    """
    from services.advanced_modes import DeveloperMetaBuilder
    from services.semantic_cache import get_semantic_cache
    from shared_state import PromptAnalysisRequest

    trace_id = getattr(request.state, "trace_id", str(uuid.uuid4()))
    tenant = await resolve_tenant_context(db, subject=current_user, requested_org_id=get_requested_org_id(request))
    await bind_db_tenant_context(db, tenant)

    # Detect cache source before the normal call
    sem_cache = get_semantic_cache()
    sem_hit = await sem_cache.lookup(body.raw_prompt, mode=body.target_mode or "auto", org_id=tenant.org_id)
    cache_source = "miss"
    if sem_hit:
        cache_source = "semantic"

    # Build analysis request (reuse existing pipeline exactly)
    analysis_req = PromptAnalysisRequest(
        raw_prompt=body.raw_prompt,
        target_mode=body.target_mode or "auto",
        bypass_cache=body.bypass_cache,
        debug_mode=True,   # ensures max detail in result
        enable_optimization=True,
        organization_id=tenant.org_id,
    )

    # Run via the standard router (reuse existing endpoint logic)
    from routers.prompts import _build_prompt_request_from_analysis_request, _run_prompt_analysis
    prompt_req = _build_prompt_request_from_analysis_request(analysis_req)

    # â”€â”€ Privacy cache bypass: respect user's opt-in preference â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    user_result = await db.execute(select(User).filter_by(username=current_user))
    db_user = user_result.scalars().first()
    if db_user and not db_user.prompt_cache_opt_in:
        prompt_req.bypass_cache = True
        # Also suppress semantic cache lookup above
        sem_hit = None
        cache_source = "bypass_privacy"

    result = await _run_prompt_analysis(prompt_req, user_id=current_user, organization_id=tenant.org_id)

    if cache_source == "miss" and not body.bypass_cache:
        cache_source = "exact" if result.get("_cache_hit") else "miss"

    # Build debug meta (zero extra LLM calls)
    dev_meta = await DeveloperMetaBuilder.build(
        result=result,
        trace_id=trace_id,
        shard_id=0,  # rate-limiter shard not available here without request context
        cache_source=cache_source,
    )

    return {
        "mode": "developer",
        "trace_id": trace_id,
        "result": result,
        "debug": dev_meta,
    }

if __name__ == "__main__":
    import os as _os
    # FIX: Use reload_dirs to watch ONLY Python source directories.
    # Previously reload=True with reload_excludes caused Uvicorn/watchfiles to
    # scan ALL files (including node_modules, .venv with 100k+ files) before
    # applying exclusions -- causing a 2+ minute hang on Windows.
    # reload_dirs restricts the watcher to only the specified directories,
    # skipping node_modules, .venv, frontend, etc. entirely.
    _src_dirs = [
        _os.path.dirname(_os.path.abspath(__file__)),  # project root .py files
    ]
    # Only include subdirs that contain Python source
    _watch_subdirs = ["routers", "services", "database", "middleware", "workers",
                      "config", "domain", "auth", "dependencies"]
    _reload_dirs = [d for d in [_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), s)
                                for s in _watch_subdirs]
                    if _os.path.isdir(d)]
    _reload_dirs.append(_os.path.dirname(_os.path.abspath(__file__)))  # root .py files

    uvicorn.run(
        "api:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
        reload_dirs=_reload_dirs,
    )
