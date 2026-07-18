"""
config/settings.py
==================
Single, validated source of truth for all application configuration.

Replaces the pattern of os.getenv() scattered across 100+ files. Import
get_settings() and access settings as typed attributes.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Optional, List

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Central application settings loaded from environment variables.
    All fields have safe defaults; production-critical fields raise at startup
    via validators.
    """
    model_config = SettingsConfigDict(
        env_file=(".env", ".env.local"),
        env_file_encoding="utf-8",
        extra="ignore"
    )

    # -- Database --------------------------------------------------------------
    database_url: str = Field(default="")
    database_readonly_url: Optional[str] = None
    db_pool_size: int = 10
    db_max_overflow: int = 5
    db_pool_timeout_seconds: int = 15
    db_pool_recycle_seconds: int = 1800
    supabase_max_connections: int = 110

    # -- Redis -----------------------------------------------------------------
    redis_url: str = Field(default="redis://localhost:6379/0")
    redis_queue_url: Optional[str] = None
    redis_cache_url: Optional[str] = None
    redis_password: str = ""
    redis_max_connections: int = 200

    # -- Auth / JWT ------------------------------------------------------------
    secret_key: str = ""
    supabase_url: str = ""
    supabase_anon_key: str = ""
    supabase_jwks_api_key: str = ""
    supabase_jwt_secret: str = ""
    jwt_public_key_pem: str = ""
    jwt_audiences: str = "authenticated,prompt-intelligence"  # Parsed to list below
    access_token_expire_minutes: int = 60
    jwks_ttl: int = 3600

    # -- LLM Providers ---------------------------------------------------------
    openai_api_key: str = ""
    openai_model: str = "gpt-4o"
    groq_api_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-3-5-sonnet-20241022"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-1.5-flash"
    ollama_base_url: str = ""

    # -- Payments --------------------------------------------------------------
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    razorpay_key_id: str = ""
    razorpay_key_secret: str = ""
    razorpay_webhook_secret: str = ""

    # -- Workers / Concurrency -------------------------------------------------
    web_concurrency: int = 4
    llm_global_concurrency: int = 20
    llm_groq_concurrency: int = 16
    llm_openai_concurrency: int = 8
    claude_concurrency: int = 6
    gemini_concurrency: int = 6
    llm_max_output_tokens: int = 10000
    optimize_timeout_seconds: int = 20

    # -- Caching ---------------------------------------------------------------
    semantic_cache_enabled: bool = True
    semantic_cache_ttl: int = 3600
    semantic_cache_ttl_jitter_pct: float = 0.10
    sem_cache_hmac_secret: str = ""

    # -- Observability ---------------------------------------------------------
    sentry_dsn: str = ""
    otel_exporter_otlp_endpoint: str = ""
    log_level: str = "INFO"

    # -- Feature Flags ---------------------------------------------------------
    enable_loadtest_bypass: bool = False
    enable_openai_enhancer: bool = False
    enable_semantic_cache: bool = True
    enable_tail_latency_hedge: bool = True
    
    enable_openai: bool = True
    enable_anthropic: bool = True
    enable_gemini: bool = True
    enable_groq: bool = True

    # -- Security --------------------------------------------------------------
    request_signing_secret: str = ""
    audit_log_hmac_secret: str = ""
    env: str = "development"
    aegis_master_key: str = ""
    capability_broker_secret: str = ""
    internal_service_hmac_secret: str = ""


    # -- Webhook Worker --
    webhook_max_retries: int = 5
    webhook_dlq_alert_threshold: int = 10
    webhook_stale_minutes: int = 5
    webhook_stream_key: str = "webhooks:incoming"
    webhook_consumer_group: str = "webhook-processors"
    webhook_block_ms: int = 5000
    webhook_batch_size: int = 10
    webhook_retry_claim_idle_ms: int = 30000

    # -- DLQ Consumer --
    dlq_poll_interval_seconds: float = 30.0
    dlq_batch_size: int = 10
    dlq_max_age_hours: int = 168

    # -- Daily Financial & Cost Worker --
    slack_webhook_finance: str = ""
    slack_webhook_cost: str = ""
    pagerduty_routing_key: str = ""
    reconciliation_drift_threshold_usd: float = 1.0
    margin_alert_threshold: float = 40.0
    burn_rate_alert_usd_hour: float = 100.0

    # -- ARQ Worker --
    v2_worker_concurrency: int = 8
    v2_worker_timeout_seconds: float = 20.0
    v2_worker_buffer: int = 256
    v2_worker_max_retries: int = 2
    v2_queue_lease_heartbeat_seconds: float = 20.0
    v2_inflight_recovery_interval_seconds: float = 30.0
    v2_stream_chunk_size: int = 200

    # -- Trust Zones & CORS --
    admin_ip_allowlist: str = ""
    secure_cookies: bool = True
    oidc_provider_url: str = ""
    app_url: str = "http://localhost:5173"
    frontend_url: str = "http://localhost:5173"
    allowed_redirect_uris: str = "http://localhost"
    app_base_url: str = "https://app.promptpilot.ai"
    vscode_auth_redirect: str = ""
    vscode_otp_ttl_seconds: int = 60
    vscode_extension_id: str = ""
    strict_cors: bool = True
    allowed_origins: str = "http://localhost:5173,http://localhost:5174,http://localhost:3000"
    allowed_extension_origins: str = ""
    enforce_https: str = "auto"
    enforce_wss: str = "auto"
    prometheus_scraper_cidr: str = ""

    # -- Redis PubSub/Lock/Billing --
    redis_pubsub_url: Optional[str] = None
    redis_pubsub_max_connections: int = 50
    redis_lock_url: Optional[str] = None
    redis_billing_url: Optional[str] = None

    # -- Vault & Cloud SQL --
    vault_addr: str = ""
    vault_role: str = "prompt-api"
    vault_db_role: str = "api-role"
    vault_kv_path: str = "secret/data/prompt-intel/production"
    vault_token: str = ""
    cloud_sql_private_ip: str = "localhost"
    
    # -- Envelope Encryption (Privacy Hardening) --
    envelope_master_key: str = ""  # Base64-encoded 256-bit key for local KMS fallback

    # -- Services / Tuning --
    enable_approximate_prompt_cache: bool = False
    chaos_enabled: bool = False
    chaos_max_duration_sec: int = 60
    chaos_default_duration_sec: int = 10
    bypass_enterprise_safe_mode: bool = False
    max_active_requests: int = 2000
    max_active_llm_calls: int = 200
    concurrency_counter_ttl: int = 120
    chaos_continuous_enabled: bool = False
    chaos_interval_sec: int = 600
    chaos_scenario_timeout: float = 10.0
    chaos_max_failures: int = 3
    pricing_version: str = "2026-06-v3"
    inr_to_usd_rate: float = 83.0
    pricing_audit_strict: bool = False
    ledger_write_timeout_seconds: float = 5.0
    ledger_queue_max_size: int = 2000
    ledger_flush_interval_seconds: float = 2.0
    billing_outbox_reconcile_interval_seconds: float = 30.0
    billing_outbox_reconcile_limit: int = 100
    ledger_stream_maxlen: int = 10000
    stream_queue_key: str = "stream:prompt_jobs"
    stream_group: str = "prompt_jobs_group"
    stream_consumer_prefix: str = "consumer-"
    stream_dlq: str = "stream:dlq:prompt_jobs"
    stream_read_count: int = 10
    stream_block_ms: int = 1000
    evaluation_cost_usd_per_request: float = 0.0
    model_costs_json: str = ""
    default_tenant_budget_usd: float = 100.0
    degradation_probe_interval_healthy: float = 10.0
    degradation_probe_interval_degraded: float = 5.0
    degradation_probe_timeout: float = 1.5
    degradation_failures_to_degrade: int = 5
    degradation_successes_to_recover: int = 1
    dist_lock_ttl_seconds: int = 90
    dist_lock_wait_seconds: float = 5.0
    dist_lock_retry_base_ms: float = 100.0
    rate_limit_shards: int = 16
    redis_health_window: int = 20
    redis_degraded_threshold: float = 0.50
    redis_unavailable_threshold: float = 0.90
    redis_slow_call_ms: float = 100.0
    redis_health_probe_interval: float = 5.0
    redis_call_timeout: float = 0.3
    drift_max_deviation_pct: float = 15.0
    drift_check_interval_sec: int = 120
    drift_soft_step_pct: float = 5.0
    slack_webhook_url: str = ""
    pareto_min_safety_weight: float = 0.15
    pareto_learning_rate: float = 0.01
    pareto_max_feedback_history: int = 500
    emergent_chaos_enabled: bool = False
    emergent_chaos_interval_sec: int = 1800
    emergent_max_duration_sec: float = 15.0
    emergent_max_concurrent_faults: int = 3
    eq_target_latency_ms: float = 400.0
    eq_target_cost_usd: float = 0.03
    eq_target_quality: float = 8.0
    eq_target_error_rate: float = 0.02
    eq_weight_latency: float = 0.20
    eq_weight_cost: float = 0.20
    eq_weight_quality: float = 0.35
    eq_weight_error_rate: float = 0.25
    eq_adapt_window: int = 60
    eq_adapt_threshold: float = 0.80
    eq_adapt_step_pct: float = 0.05
    eq_convergence_threshold: float = 0.10
    supabase_service_role_key: str = ""
    failure_similarity_threshold: float = 0.85
    failure_store_max_entries: int = 500
    replay_compression_threshold: int = 3
    compression_relaxation_factor: float = 0.5
    feedback_window_sec: int = 3600
    tuning_interval_sec: int = 300
    tuning_cooldown_sec: int = 120
    tuning_min_signals: int = 20
    tuning_max_comp_delta: float = 0.03
    tuning_max_sim_delta: float = 0.02

    openclass_chaos_enabled: bool = False
    openclass_chaos_interval_sec: int = 2400
    openclass_max_faults: int = 4
    openclass_mutation_rate: float = 0.3
    byok_free_monthly_limit: int = 50
    v2_queue_lease_ttl_seconds: int = 120

    # -- New Secrets / Fallbacks to fail-fast --
    attestation_hmac_secret: str = ""
    tenant_namespace_salt: str = ""
    mfa_secret_enc_key: str = ""
    jwt_secret_key: str = ""
    access_token_ttl_seconds: int = 900
    tool_signing_key: str = ""
    tool_sig_tol_seconds: int = 120
    secret_rotation_grace_seconds: int = 900
    capability_signing_key: str = ""
    attest_redis_ttl_seconds: int = 86400
    capability_token_ttl: int = 300
    region: str = "us-east"
    test_mode: bool = False
    sovereign_region: str = "EU"
    tool_exec_timeout_s: int = 30
    tool_max_mem_mb: int = 256
    tool_max_output_bytes: int = 10485760
    tool_max_fds: int = 100
    token_budget_avg_output: int = 400
    token_budget_cost_per_1k: float = 0.002
    token_budget_free: int = 4000
    token_budget_starter: int = 8000
    token_budget_pro: int = 20000
    token_budget_team: int = 60000
    token_budget_enterprise: int = 60000
    token_budget_unlimited: int = 999999
    triage_utility_ceiling: float = 0.25
    triage_reasoning_floor: float = 0.70
    memory_short_ttl_seconds: int = 86400
    memory_short_max_entries: int = 20
    memory_similarity_threshold: float = 0.80
    memory_decay_factor: float = 0.95
    memory_decay_min_score: float = 0.10
    memory_top_k: int = 5
    pkce_state_ttl_seconds: int = 600
    pkce_code_ttl_seconds: int = 60
    margin_at_risk_pct: float = 0.50
    containment_drift_multiplier: int = 1000
    risk_thresh_throttle: int = 40
    risk_thresh_captcha: int = 60
    risk_thresh_disable_stream: int = 80
    risk_thresh_disable: int = 95
    risk_token_velocity_limit: int = 50000
    abuse_spike_threshold: int = 50
    company_gstin: str = ""
    company_state_code: str = "29"
    gst_rate: float = 0.18
    ws_auth_nonce_ttl_seconds: int = 300
    ws_client_buffer: int = 50
    ws_send_timeout: float = 2.0
    ws_max_connections: int = 5000
    ws_reauth_interval_seconds: int = 300
    ws_conn_rate_limit: int = 10  # Max new WS connections per IP
    ws_conn_rate_window: int = 60  # Per minute window
    usage_ttl_seconds: int = 3024000
    abuse_window_seconds: int = 3600
    execution_lineage_stream: str = "stream:execution_lineage"
    v2_queue_partitions: int = 4
    v2_queue_max_depth: int = 500
    v2_queue_soft_depth: int = 350
    v2_worker_p95_high_ms: int = 4000
    v2_queue_wait_high_ms: int = 1500
    qos_concurrency_pressure_pct: float = 0.80
    global_request_ceiling: int = 100
    routing_margin_floor_pct: float = 40.0
    tenant_rate_limit_rps: float = 100.0
    tenant_rate_limit_burst: int = 150
    tenant_rate_limit_window_seconds: int = 1
    require_tenant_header: bool = True
    platform_enforcement_severity: str = "audit"
    analytics_cache_ttl_seconds: float = 15.0
    analytics_cache_beta: float = 1.0
    app_version: str = "0.0.0"
    sentry_traces_sample_rate: float = 0.1
    queue_max_concurrent: int = 50
    enable_prompt_engine: bool = False
    log_file: str = "logs/app.log"
    log_max_bytes: int = 10485760
    log_backup_count: int = 5
    log_to_console: bool = True
    log_dir: str = ""
    logging_user_id_salt: str = ""
    debate_timeout_seconds: int = 10
    admin_api_key: str = ""
    razorpay_webhook_secret_prev: str = ""
    razorpay_webhook_secret_previous: str = ""
    stripe_webhook_secret_prev: str = ""
    razorpay_api_secret: str = ""
    stripe_api_secret: str = ""
    falco_webhook_secret: str = ""

    @property
    def jwt_audiences_list(self) -> List[str]:
        return [a.strip() for a in self.jwt_audiences.split(",") if a.strip()]

    @model_validator(mode='after')
    def setup_defaults(self) -> "Settings":
        if not self.redis_queue_url:
            self.redis_queue_url = self.redis_url
        if not self.redis_cache_url:
            self.redis_cache_url = self.redis_url
        return self
        
    @model_validator(mode='after')
    def validate_production_secrets(self) -> "Settings":
        if self.is_production:
            if not self.aegis_master_key or len(self.aegis_master_key) < 32 or self.aegis_master_key.startswith("default-aegis"):
                raise ValueError("AEGIS_MASTER_KEY is required and must be secure in production.")
            if not self.secret_key or len(self.secret_key) < 32 or self.secret_key == "CHANGE_ME_IN_PRODUCTION" or "change-me" in self.secret_key:
                raise ValueError("SECRET_KEY is required and must be secure in production.")
            if not self.audit_log_hmac_secret or len(self.audit_log_hmac_secret) < 32:
                raise ValueError("AUDIT_LOG_HMAC_SECRET is required and must be secure in production.")
            if not self.sem_cache_hmac_secret or len(self.sem_cache_hmac_secret) < 32:
                raise ValueError("SEM_CACHE_HMAC_SECRET is required and must be secure in production.")
            if not self.request_signing_secret or len(self.request_signing_secret) < 32:
                raise ValueError("REQUEST_SIGNING_SECRET is required and must be secure in production.")
            if not self.capability_broker_secret or len(self.capability_broker_secret) < 32:
                raise ValueError("CAPABILITY_BROKER_SECRET is required and must be secure in production.")
            if not self.internal_service_hmac_secret or len(self.internal_service_hmac_secret) < 32:
                raise ValueError("INTERNAL_SERVICE_HMAC_SECRET is required and must be secure in production.")
            if not self.attestation_hmac_secret or len(self.attestation_hmac_secret) < 32 or "dev-attest" in self.attestation_hmac_secret:
                raise ValueError("ATTESTATION_HMAC_SECRET is required and must be secure in production.")
            if not self.mfa_secret_enc_key or len(self.mfa_secret_enc_key) < 32:
                raise ValueError("MFA_SECRET_ENC_KEY is required and must be secure in production.")
            if not self.jwt_secret_key or len(self.jwt_secret_key) < 32 or "change-me" in self.jwt_secret_key:
                raise ValueError("JWT_SECRET_KEY is required and must be secure in production.")
            if not self.tool_signing_key or len(self.tool_signing_key) < 32 or "dev-tool" in self.tool_signing_key:
                raise ValueError("TOOL_SIGNING_KEY is required and must be secure in production.")
            if not self.capability_signing_key or len(self.capability_signing_key) < 32 or "dev-secret" in self.capability_signing_key:
                raise ValueError("CAPABILITY_SIGNING_KEY is required and must be secure in production.")
            # C-3 FIX: tenant_namespace_salt must never be the insecure default in production
            if not self.tenant_namespace_salt or self.tenant_namespace_salt in ("default-salt", "") or len(self.tenant_namespace_salt) < 16:
                raise ValueError("TENANT_NAMESPACE_SALT is required and must be ≥16 chars in production.")
            # C-1 FIX: admin_api_key must be set explicitly in production; never accept the empty default
            if not self.admin_api_key or len(self.admin_api_key) < 32:
                raise ValueError("ADMIN_API_KEY is required and must be ≥32 chars in production.")
            # H-4 FIX: database_url must be set explicitly; no default URL
            if not self.database_url:
                raise ValueError("DATABASE_URL is required in production.")
        return self

    @property
    def is_production(self) -> bool:
        return self.env.lower() in ("production", "prod")

    @property
    def is_development(self) -> bool:
        return self.env.lower() in ("development", "dev", "local")

    @property
    def is_sqlite(self) -> bool:
        return "sqlite" in self.database_url

    def get_env(self, key: str, default: Optional[str] = None) -> Optional[str]:
        import os
        return os.environ.get(key, default)

    def __repr__(self) -> str:
        return f"<Settings env={self.env!r} db={self.database_url[:30]!r}...>"


@lru_cache(maxsize=1)
def _get_cached_settings() -> Settings:
    return Settings()


def get_settings() -> Settings:
    """
    Return application settings. Bypasses cache in tests to allow monkeypatching.
    """
    import sys
    if "pytest" in sys.modules:
        return Settings()
    return _get_cached_settings()
