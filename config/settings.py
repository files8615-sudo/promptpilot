"""
config/settings.py
==================
Single, validated source of truth for all application configuration.

Replaces the pattern of os.getenv() scattered across 100+ files. Import
get_settings() and access settings as typed attributes.

Usage
-----
    from config.settings import get_settings
    settings = get_settings()
    pool_size = settings.db_pool_size

The @lru_cache ensures settings are read once at startup — not re-evaluated
on every call. This also makes it easy to override in tests:

    from unittest.mock import patch
    with patch("config.settings.get_settings") as m:
        m.return_value = Settings(database_url="sqlite+aiosqlite:///:memory:", ...)
"""
from __future__ import annotations

import os
from functools import lru_cache
from typing import Optional


# -- Minimal settings class without pydantic-settings dependency --------------
# Uses stdlib only so this module can be imported at any point in the boot
# sequence without triggering heavy dependency loading.

class Settings:
    """
    Central application settings loaded from environment variables.
    All fields have safe defaults; production-critical fields raise at startup
    via check_production_safety_attestation() in api.py.
    """

    # -- Database --------------------------------------------------------------
    database_url: str
    database_readonly_url: Optional[str]
    db_pool_size: int
    db_max_overflow: int
    db_pool_timeout_seconds: int
    db_pool_recycle_seconds: int
    supabase_max_connections: int

    # -- Redis -----------------------------------------------------------------
    redis_url: str
    redis_queue_url: str
    redis_cache_url: str
    redis_password: str
    redis_max_connections: int

    # -- Auth / JWT ------------------------------------------------------------
    secret_key: str
    supabase_url: str
    supabase_anon_key: str
    supabase_jwt_secret: str
    jwt_audiences: list[str]
    access_token_expire_minutes: int
    jwks_ttl: int

    # -- LLM Providers ---------------------------------------------------------
    openai_api_key: str
    openai_model: str
    groq_api_key: str
    groq_model: str
    minimax_api_key: str
    glm_api_key: str

    # -- Payments --------------------------------------------------------------
    stripe_secret_key: str
    stripe_webhook_secret: str
    razorpay_key_id: str
    razorpay_key_secret: str
    razorpay_webhook_secret: str

    # -- Workers / Concurrency -------------------------------------------------
    web_concurrency: int
    llm_global_concurrency: int
    llm_groq_concurrency: int
    llm_openai_concurrency: int
    llm_max_output_tokens: int
    optimize_timeout_seconds: int

    # -- Caching ---------------------------------------------------------------
    semantic_cache_enabled: bool
    semantic_cache_ttl: int
    semantic_cache_ttl_jitter_pct: float
    sem_cache_hmac_secret: str

    # -- Observability ---------------------------------------------------------
    sentry_dsn: str
    otel_exporter_otlp_endpoint: str
    log_level: str

    # -- Feature Flags ---------------------------------------------------------
    enable_loadtest_bypass: bool
    enable_openai_enhancer: bool
    enable_semantic_cache: bool
    enable_tail_latency_hedge: bool

    # -- Security --------------------------------------------------------------
    request_signing_secret: str
    audit_log_hmac_secret: str
    env: str

    # -- WebSocket -------------------------------------------------------------
    ws_conn_rate_limit: int
    ws_conn_rate_window: int

    def __init__(self) -> None:
        _e = os.getenv  # shorthand

        # Database
        self.database_url             = _e("DATABASE_URL", "postgresql://appuser:password@localhost:5432/appuser")
        self.database_readonly_url    = _e("DATABASE_READONLY_URL") or None
        self.db_pool_size             = int(_e("DB_POOL_SIZE", "10"))
        self.db_max_overflow          = int(_e("DB_MAX_OVERFLOW", "5"))
        self.db_pool_timeout_seconds  = int(_e("DB_POOL_TIMEOUT_SECONDS", "15"))
        self.db_pool_recycle_seconds  = int(_e("DB_POOL_RECYCLE_SECONDS", "1800"))
        self.supabase_max_connections = int(_e("SUPABASE_MAX_CONNECTIONS", "110"))

        # Redis
        self.redis_url             = _e("REDIS_URL", "redis://localhost:6379/0")
        self.redis_queue_url       = _e("REDIS_QUEUE_URL") or self.redis_url
        self.redis_cache_url       = _e("REDIS_CACHE_URL") or self.redis_url
        self.redis_password        = _e("REDIS_PASSWORD", "")
        self.redis_max_connections = int(_e("REDIS_MAX_CONNECTIONS", "200"))

        # Auth
        self.secret_key                   = _e("SECRET_KEY", "")
        self.supabase_url                 = _e("SUPABASE_URL", "")
        self.supabase_anon_key            = _e("SUPABASE_ANON_KEY", "")
        self.supabase_jwt_secret          = _e("SUPABASE_JWT_SECRET", "")
        self.jwt_audiences                = [a.strip() for a in _e("JWT_AUDIENCES", "authenticated,prompt-intelligence").split(",") if a.strip()]
        self.access_token_expire_minutes  = int(_e("ACCESS_TOKEN_EXPIRE_MINUTES", "60"))
        self.jwks_ttl                     = int(_e("JWKS_TTL", "3600"))

        # LLM
        self.openai_api_key   = _e("OPENAI_API_KEY", "")
        self.openai_model     = _e("OPENAI_MODEL", "gpt-4o")
        self.groq_api_key     = _e("GROQ_API_KEY", "")
        self.groq_model       = _e("GROQ_MODEL", "llama-3.3-70b-versatile")
        self.minimax_api_key  = _e("MINIMAX_API_KEY", "")
        self.glm_api_key      = _e("GLM_API_KEY", "")

        # Payments
        self.stripe_secret_key      = _e("STRIPE_SECRET_KEY", "")
        self.stripe_webhook_secret  = _e("STRIPE_WEBHOOK_SECRET", "")
        self.razorpay_key_id        = _e("RAZORPAY_KEY_ID", "")
        self.razorpay_key_secret    = _e("RAZORPAY_KEY_SECRET", "")
        self.razorpay_webhook_secret = _e("RAZORPAY_WEBHOOK_SECRET", "")

        # Workers
        self.web_concurrency            = int(_e("WEB_CONCURRENCY", "4"))
        self.llm_global_concurrency     = int(_e("LLM_GLOBAL_CONCURRENCY", "20"))
        self.llm_groq_concurrency       = int(_e("LLM_GROQ_CONCURRENCY", "16"))
        self.llm_openai_concurrency     = int(_e("LLM_OPENAI_CONCURRENCY", "6"))
        self.llm_max_output_tokens      = int(_e("LLM_MAX_OUTPUT_TOKENS", "10000"))
        self.optimize_timeout_seconds   = int(_e("OPTIMIZE_TIMEOUT_SECONDS", "20"))

        # Caching
        self.semantic_cache_enabled        = _e("SEMANTIC_CACHE_ENABLED", "true").lower() in ("1","true","yes")
        self.semantic_cache_ttl            = int(_e("SEMANTIC_CACHE_TTL", "3600"))
        self.semantic_cache_ttl_jitter_pct = float(_e("SEM_CACHE_TTL_JITTER_PCT", "0.10"))
        self.sem_cache_hmac_secret         = _e("SEM_CACHE_HMAC_SECRET", "")

        # Observability
        self.sentry_dsn                    = _e("SENTRY_DSN", "")
        self.otel_exporter_otlp_endpoint   = _e("OTEL_EXPORTER_OTLP_ENDPOINT", "")
        self.log_level                     = _e("LOG_LEVEL", "INFO")

        # Feature flags
        self.enable_loadtest_bypass        = _e("ENABLE_LOADTEST_BYPASS", "false").lower() in ("1","true","yes")
        self.enable_openai_enhancer        = _e("ENABLE_OPENAI_ENHANCER", "false").lower() in ("1","true","yes")
        self.enable_semantic_cache         = _e("ENABLE_SEMANTIC_CACHE", "true").lower() in ("1","true","yes")
        self.enable_tail_latency_hedge     = _e("ENABLE_TAIL_LATENCY_HEDGE", "true").lower() in ("1","true","yes")

        # Security
        self.request_signing_secret    = _e("REQUEST_SIGNING_SECRET", "")
        self.audit_log_hmac_secret     = _e("AUDIT_LOG_HMAC_SECRET", "")
        self.env                       = _e("ENV", "development")

        # WebSocket
        self.ws_conn_rate_limit   = int(_e("WS_CONN_RATE_LIMIT", "10"))
        self.ws_conn_rate_window  = int(_e("WS_CONN_RATE_WINDOW", "60"))

    @property
    def is_production(self) -> bool:
        return self.env.lower() in ("production", "prod")

    @property
    def is_development(self) -> bool:
        return self.env.lower() in ("development", "dev", "local")

    @property
    def is_sqlite(self) -> bool:
        return "sqlite" in self.database_url

    def __repr__(self) -> str:
        return f"<Settings env={self.env!r} db={self.database_url[:30]!r}...>"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """
    Return cached application settings.

    Settings are read once at first call and cached for the process lifetime.
    Use this in service code instead of os.getenv() directly.

    In tests, call get_settings.cache_clear() after patching environment
    variables to force a fresh Settings instance.
    """
    return Settings()

