from sqlalchemy import Column, Integer, String, Text, DateTime, JSON, Boolean, ForeignKey, Float, Numeric, Index, event, func, UniqueConstraint, CheckConstraint, BigInteger
from sqlalchemy.orm import Session, declarative_base, relationship, with_loader_criteria
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from datetime import datetime, timezone
import os
from dataclasses import dataclass

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://appuser:password@localhost:5432/appuser")
DATABASE_READONLY_URL = os.getenv("DATABASE_READONLY_URL", DATABASE_URL)

# Convert to async dials
if DATABASE_URL.startswith("sqlite:///"):
    DATABASE_URL = DATABASE_URL.replace("sqlite:///", "sqlite+aiosqlite:///")
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+asyncpg://")

if DATABASE_READONLY_URL.startswith("sqlite:///"):
    DATABASE_READONLY_URL = DATABASE_READONLY_URL.replace("sqlite:///", "sqlite+aiosqlite:///")
elif DATABASE_READONLY_URL.startswith("postgresql://"):
    DATABASE_READONLY_URL = DATABASE_READONLY_URL.replace("postgresql://", "postgresql+asyncpg://")

# Primary read-write engine.
# Supabase transaction pooler (pgbouncer/Supavisor, port 6543) is incompatible
# with asyncpg's prepared-statement cache. Two parameters are required:
#   - prepared_statement_cache_size=0  : asyncpg 0.28+ name for statement_cache_size
#   - prepare_threshold=None           : fully disables protocol-level prepared stmts
# Both are needed because SQLAlchemy 2.0's dialect.initialize() fires a SELECT
# before the user-level cache setting takes effect.
# timeout=30 covers Supabase cold-start / SSL handshake latency (was 5s — too short).
_BASE_ASYNCPG_ARGS: dict = {"timeout": 30, "command_timeout": 30}
_SUPABASE_POOLER_ARGS: dict = {
    **_BASE_ASYNCPG_ARGS,
    "prepared_statement_cache_size": 0,  # asyncpg 0.28+ (replaces statement_cache_size)
    "prepare_threshold": None,            # fully disable prepared statements (asyncpg 0.28+)
    "statement_cache_size": 0,            # asyncpg <0.28 compat shim (no-op on newer)
}
_ASYNCPG_CONNECT_ARGS = _SUPABASE_POOLER_ARGS if "pooler.supabase" in DATABASE_URL else _BASE_ASYNCPG_ARGS

# Safe pool-size calculation.
#
# Supabase connection limits by plan:
#   Free:       60 total connections
#   Pro:       120 total connections
#   Supavisor: ~500–1000 (set SUPABASE_MAX_CONNECTIONS accordingly)
#
# Formula: split SUPABASE_MAX_CONNECTIONS across both engines and worker
# processes so we never exhaust the Postgres max_connections ceiling.
# SUPABASE_MAX_CONNECTIONS should reflect the TOTAL available to this app
# (i.e. plan limit minus headroom for admin/migrations).
#
# Workers default to WEB_CONCURRENCY (always set this explicitly).
# WARNING: multiprocessing.cpu_count() is NOT safe inside containers — it
# returns the host CPU count, not the container's cgroup CPU limit.
# This means the pool can be severely over/under-provisioned in Kubernetes.
import logging as _log
_worker_count = int(os.getenv("WEB_CONCURRENCY", "4"))
if not os.getenv("WEB_CONCURRENCY") and os.getenv("ENV", "").lower() in ("production", "prod", "staging"):
    _log.getLogger(__name__).warning(
        "WEB_CONCURRENCY is not set — defaulting to 4 workers. "
        "Set WEB_CONCURRENCY explicitly in your deployment manifest to avoid "
        "incorrect connection pool sizing inside containers."
    )
_db_max_conns  = int(os.getenv("SUPABASE_MAX_CONNECTIONS", "50"))  # Free tier: 60, Pro: 120 (10 reserved for admin)
_reserve       = max(5, _db_max_conns // 10)                         # keep 10% free for admin/migrations
_usable        = max(10, _db_max_conns - _reserve)

# Primary: 60% of usable budget; Read replica: 40%.
_primary_budget  = max(5, (_usable * 6 // 10) // _worker_count)
_replica_budget  = max(2, (_usable * 4 // 10) // _worker_count)

base_pool_size    = _primary_budget if "sqlite" not in DATABASE_URL else 5
base_max_overflow = max(2, _primary_budget // 3) if "sqlite" not in DATABASE_URL else 10

base_readonly_pool     = _replica_budget if "sqlite" not in DATABASE_READONLY_URL else 5
base_readonly_overflow = max(1, _replica_budget // 3) if "sqlite" not in DATABASE_READONLY_URL else 10

engine_kwargs = {}
if "sqlite" not in DATABASE_URL:
    engine_kwargs.update({
        "pool_size": int(os.getenv("DB_POOL_SIZE", str(base_pool_size))),
        "max_overflow": int(os.getenv("DB_MAX_OVERFLOW", str(base_max_overflow))),
        "pool_timeout": int(os.getenv("DB_POOL_TIMEOUT_SECONDS", "15")),
    })

engine = create_async_engine(
    DATABASE_URL,
    echo=False,
    pool_recycle=int(os.getenv("DB_POOL_RECYCLE_SECONDS", "1800")),
    pool_pre_ping=True,
    connect_args=_ASYNCPG_CONNECT_ARGS,
    **engine_kwargs,
)

@event.listens_for(engine.sync_engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    if engine.name == "sqlite":
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()

# Read-replica engine for analytics / SELECT-heavy queries.
# Falls back to the primary URL if DATABASE_READONLY_URL is not set.
_ASYNCPG_READONLY_CONNECT_ARGS = _SUPABASE_POOLER_ARGS if "pooler.supabase" in DATABASE_READONLY_URL else _BASE_ASYNCPG_ARGS

read_engine_kwargs = {}
if "sqlite" not in DATABASE_READONLY_URL:
    read_engine_kwargs.update({
        "pool_size": int(os.getenv("DB_READONLY_POOL_SIZE", str(base_readonly_pool))),
        "max_overflow": int(os.getenv("DB_READONLY_MAX_OVERFLOW", str(base_readonly_overflow))),
        "pool_timeout": int(os.getenv("DB_POOL_TIMEOUT_SECONDS", "15")),
    })

read_engine = create_async_engine(
    DATABASE_READONLY_URL,
    echo=False,
    pool_recycle=1800,
    pool_pre_ping=True,
    connect_args=_ASYNCPG_READONLY_CONNECT_ARGS,
    **read_engine_kwargs,
)

AsyncSessionLocal = async_sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

# Use for read-only analytics queries to offload the primary
AsyncReadSessionLocal = async_sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=read_engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

async def close_db_engine():
    """Gracefully dispose of all database engine pools."""
    for eng in (engine, read_engine):
        if eng:
            await eng.dispose()

Base = declarative_base()


class OrgScopedMixin:
    org_id = Column(Integer, nullable=True, index=True)


class TenantScopedMixin:
    # Use string UUIDs to avoid DB-specific UUID types in model definitions here.
    tenant_id = Column(String(36), nullable=True, index=True)


def utcnow() -> datetime:
    # Avoid deprecated datetime.utcnow() while keeping storage naive-UTC for existing schemas.
    return datetime.now(timezone.utc).replace(tzinfo=None)

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), unique=True, nullable=False)
    email = Column(String(255), unique=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    is_active = Column(Boolean, default=True)
    consent_tos = Column(Boolean, default=False, nullable=False)
    consent_timestamp = Column(DateTime, nullable=True)
    prompt_cache_opt_in = Column(Boolean, default=True, nullable=False)
    encrypted_dek = Column(Text, nullable=True)
    # DEPRECATED: plaintext key. Migration b2d1efdb3d0b nullifies this column.
    # New callers must use the ApiKey table (key_prefix + key_hash_sha256).
    # TODO: drop this column after canary period confirms zero reads.
    api_key = Column(String(255), unique=True, nullable=True)
    api_key_hash = Column(String(64), unique=True, nullable=True, index=True)  # SHA-256 hex; replaces plaintext api_key
    api_key_prefix = Column(String(12), nullable=True, index=True)  # prefix for fast lookup

    # Privacy Hardening: Consent management
    consent_ai_processing = Column(Boolean, default=True, nullable=False, comment="AI processing consent (onboarding)")
    external_ai_enabled = Column(Boolean, default=True, nullable=False, comment="Allow external AI calls")
    privacy_policy_version = Column(String(20), nullable=True, comment="Accepted privacy policy version")
    terms_version = Column(String(20), nullable=True, comment="Accepted terms version")

    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    # Relationships
    analyses = relationship("PromptAnalysis", back_populates="user")
    feedbacks = relationship("UserFeedback", back_populates="user")
    organizations = relationship("OrganizationMember", back_populates="user")
    api_keys = relationship("ApiKey", back_populates="owner", cascade="all, delete-orphan")
    devices = relationship("UserDevice", back_populates="user", cascade="all, delete-orphan")


class UserDevice(Base):
    """
    Device Registry tracking VS Code extensions and other clients.
    """
    __tablename__ = "user_devices"

    id = Column(String(36), primary_key=True, index=True) # UUID
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    device_id = Column(String(255), nullable=False, index=True)
    client_version = Column(String(50), nullable=True)
    last_seen_at = Column(DateTime, default=utcnow)
    is_revoked = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=utcnow)
    
    user = relationship("User", back_populates="devices")
    
    __table_args__ = (
        UniqueConstraint("user_id", "device_id", name="uq_user_device"),
    )


class ApiKey(Base):
    """
    Production API key store.
    Full key is NEVER stored — only prefix (indexed) + SHA-256 hash.

    Key format: sk-opt-{prefix}.{secret}
    Example:    sk-opt-abcd1234efgh.xxxxxxxxxxxxxxxx...

    Lookup flow:
      1. Extract prefix from raw key
      2. WHERE key_prefix = :prefix  (fast indexed scan)
      3. sha256(raw_key) == key_hash_sha256  (constant-time compare)
      4. revoked_at IS NULL
      5. Scope check
    """
    __tablename__ = "api_keys"

    id              = Column(Integer, primary_key=True, index=True)
    user_id         = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)

    # Key material (never plaintext)
    key_prefix      = Column(String(12), nullable=False, index=True)
    key_hash_sha256 = Column(String(64), nullable=False, unique=True)

    # Metadata
    name            = Column(String(120), nullable=True)                 # human label
    scopes          = Column(JSON, nullable=False, default=list)         # ["inference:read", ...]
    created_by_ip   = Column(String(45), nullable=True)                  # INET as string (IPv4/IPv6)
    user_agent_hint = Column(String(255), nullable=True)

    # Lifecycle
    created_at      = Column(DateTime, default=utcnow, nullable=False, index=True)
    last_used_at    = Column(DateTime, nullable=True)
    revoked_at      = Column(DateTime, nullable=True, index=True)
    expires_at      = Column(DateTime, nullable=True)

    owner = relationship("User", back_populates="api_keys")

    __table_args__ = (
        Index("ix_api_keys_user_active", "user_id", "revoked_at"),
    )

    @property
    def is_active(self) -> bool:
        if self.revoked_at is not None:
            return False
        if self.expires_at is not None and self.expires_at < utcnow():
            return False
        return True


class ApiKeyAuditLog(Base):
    """
    Append-only per-request audit trail for API-key-authenticated calls.
    Never mutated after insert.
    """
    __tablename__ = "api_key_audit_logs"

    id          = Column(BigInteger, primary_key=True, autoincrement=True)
    key_prefix  = Column(String(12), nullable=False, index=True)
    user_id     = Column(String(255), nullable=True, index=True)
    ip          = Column(String(45), nullable=True)
    user_agent  = Column(String(512), nullable=True)
    endpoint    = Column(String(255), nullable=False)
    method      = Column(String(10), nullable=False)
    success     = Column(Boolean, nullable=False, default=True)
    ts          = Column(DateTime, nullable=False, default=utcnow, index=True)

    __table_args__ = (
        Index("ix_api_key_audit_prefix_ts", "key_prefix", "ts"),
    )



class PromptAnalysis(OrgScopedMixin, Base):
    __tablename__ = "prompt_analyses"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    tenant_key = Column(String(100), nullable=True, index=True)
    raw_prompt = Column(Text, nullable=False)
    audience = Column(String(255))
    output_format = Column(String(255))
    tone = Column(String(255))
    domain = Column(String(255))
    chatbot_name = Column(String(255), default="AI chatbot")
    constraints = Column(JSON)  # List of strings
    context_notes = Column(JSON)  # List of strings
    request_extras = Column(JSON, nullable=True)  # GTM fields and future optional request metadata

    # Analysis results
    normalized_goal = Column(Text)
    task_type = Column(String(255))
    analysis_domain = Column(String(255))
    analysis_output_format = Column(String(255))
    analysis_tone = Column(String(255))
    missing_fields = Column(JSON)
    risk_flags = Column(JSON)
    clarifying_questions = Column(JSON)
    quality_focus = Column(JSON)

    # Generated content
    best_prompt = Column(Text)
    variants = Column(JSON)  # List of variant objects
    scorecards = Column(JSON)  # List of scorecard objects

    # Optimization data
    optimization_data = Column(JSON)
    debugger_report = Column(JSON)
    cost_estimate = Column(JSON)
    ab_test_data = Column(JSON)
    model_provider = Column(String(100))
    model_name = Column(String(120))
    scoring_engine = Column(JSON)
    ai_evaluation = Column(JSON)

    # Metadata
    execution_mode = Column(String(255))
    enable_optimization = Column(Boolean, default=False)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    # Privacy Hardening: Encrypted prompt storage (envelope encryption)
    encrypted_raw_prompt = Column(JSON, nullable=True, comment="Envelope-encrypted raw_prompt")
    encrypted_best_prompt = Column(JSON, nullable=True, comment="Envelope-encrypted best_prompt")
    encryption_version = Column(String(10), nullable=True, server_default="v2", comment="Encryption version")

    # Relationships
    user = relationship("User", back_populates="analyses")
    feedbacks = relationship("UserFeedback", back_populates="analysis")

class UserFeedback(OrgScopedMixin, Base):
    __tablename__ = "user_feedbacks"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    tenant_key = Column(String(100), nullable=True, index=True)
    analysis_id = Column(Integer, ForeignKey("prompt_analyses.id"), nullable=False)
    rating = Column(Integer, nullable=False)  # 1-5 stars
    feedback_text = Column(Text)
    improvement_suggestions = Column(JSON)
    created_at = Column(DateTime, default=utcnow)

    # Relationships
    user = relationship("User", back_populates="feedbacks")
    analysis = relationship("PromptAnalysis", back_populates="feedbacks")


class Organization(OrgScopedMixin, Base):
    __tablename__ = "organizations"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(150), nullable=False)
    owner_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    
    # Privacy Hardening: Retention override
    retention_override_days = Column(Integer, nullable=True, comment="Custom retention period")
    
    created_at = Column(DateTime, default=utcnow)


class Workspace(OrgScopedMixin, Base):
    __tablename__ = "workspaces"

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    name = Column(String(150), nullable=False)
    
    # Privacy Hardening: Workspace privacy settings
    privacy_mode = Column(String(32), default="standard", nullable=False, comment="standard|zero_retention|byok")
    data_residency = Column(String(10), nullable=True, comment="US|EU|APAC")
    
    created_at = Column(DateTime, default=utcnow)


class OrganizationMember(OrgScopedMixin, Base):
    __tablename__ = "organization_members"

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    role = Column(String(50), default="member")
    created_at = Column(DateTime, default=utcnow)

    user = relationship("User", back_populates="organizations")


class Plan(Base):
    __tablename__ = "plans"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(50), unique=True, nullable=False)
    name = Column(String(120), nullable=False)
    monthly_prompt_limit = Column(Integer, default=100)
    max_workspaces = Column(Integer, default=1)
    price_inr = Column(Numeric(18, 8), default=0.0)
    active = Column(Boolean, default=True)
    # Enforcement fields (nullable for backward compatibility)
    managed_cost_ceiling_usd = Column(Numeric(10, 4), nullable=True)
    rate_limit_per_minute = Column(Integer, nullable=True)
    byok_request_cap = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=utcnow)


class Subscription(OrgScopedMixin, Base):
    __tablename__ = "subscriptions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True)
    plan_id = Column(Integer, ForeignKey("plans.id"), nullable=False)
    active = Column(Boolean, default=True)
    quota_used = Column(Integer, default=0)
    period_start = Column(DateTime, default=utcnow)
    period_end = Column(DateTime, default=utcnow)
    payment_provider = Column(String(30), default="")
    external_customer_id = Column(String(120), default="")
    created_at = Column(DateTime, default=utcnow)
    # P2-2: Optimistic-lock counter. Incremented on every state mutation.
    # Included in WS events so clients can detect out-of-order delivery.
    subscription_version = Column(Integer, nullable=False, default=0, server_default="0")

    __table_args__ = (
        Index("ix_subscriptions_user_active", "user_id", "active"),
        # Financial invariant: exactly one active subscription per (user, org).
        # Postgres: CREATE UNIQUE INDEX ... ON subscriptions(user_id, COALESCE(organization_id, 0)) WHERE active = TRUE;
        # SQLite does not support partial unique indexes, so we enforce via application-level
        # validation in get_or_create_subscription and a trigger/check where possible.
        # The Index below works on Postgres with postgresql_where.
        Index(
            "uq_active_subscription_per_user_org",
            "user_id",
            "organization_id",
            unique=True,
            postgresql_where=Column("active") == True,
        ),
    )


class UsageRecord(OrgScopedMixin, Base):
    __tablename__ = "usage_records"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True)
    prompt_tokens = Column(Integer, default=0)
    output_tokens = Column(Integer, default=0)
    total_tokens = Column(Integer, default=0)
    estimated_cost_inr = Column(Numeric(18, 8), default=0.0)
    created_at = Column(DateTime, default=utcnow)


class BillingLedger(OrgScopedMixin, Base):
    __tablename__ = "billing_ledgers"

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True, index=True)
    period_start = Column(DateTime, nullable=False)
    period_end = Column(DateTime, nullable=False)
    total_prompt_tokens = Column(Integer, default=0)
    total_output_tokens = Column(Integer, default=0)
    total_estimated_cost_inr = Column(Numeric(18, 8), default=0.0)
    billed_amount_inr = Column(Numeric(18, 8), default=0.0)
    status = Column(String(50), default="open") # open, billed, reconciled, mismatch
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class ProcessedWebhook(Base):
    __tablename__ = "processed_webhooks"

    id = Column(Integer, primary_key=True, index=True)
    provider = Column(String(50), nullable=False) # 'stripe', 'razorpay'
    event_id = Column(String(255), unique=True, nullable=False)
    status = Column(String(50), default="processing") # processing, completed, failed, rejected
    
    # ISSUE-10: Dead-letter queue fields for failed webhooks
    payload = Column(JSON, nullable=True)
    error_msg = Column(Text, nullable=True)

    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class SubscriptionEvent(Base):
    """
    P2-3: Append-only, tamper-evident subscription state log.

    Every plan transition (upgrade, downgrade, cancel, reactivate) is recorded
    here. Rows are NEVER updated. This provides a complete, auditable history
    for billing disputes, chargebacks, and compliance requirements.

    subscription_version matches Subscription.subscription_version at the time
    of the event and can be used to reconstruct subscription state at any point.
    """
    __tablename__ = "subscription_events"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    user_id = Column(String(255), nullable=False, index=True)
    org_id = Column(Integer, nullable=True, index=True)

    # State transition
    event_type = Column(String(32), nullable=False)     # upgraded | downgraded | cancelled | reactivated
    from_plan = Column(String(50), nullable=True)       # previous plan code (null on first activation)
    to_plan = Column(String(50), nullable=False)        # new plan code

    # Financial reference
    provider = Column(String(32), nullable=True)        # razorpay | stripe | manual
    provider_event_id = Column(String(255), nullable=True, index=True)  # webhook event_id
    amount_inr = Column(Numeric(14, 4), nullable=True)

    # Optimistic-lock version at time of event
    subscription_version = Column(Integer, nullable=False, default=0)

    # Append-only timestamp — never updated
    created_at = Column(DateTime, default=utcnow, nullable=False, index=True)

    __table_args__ = (
        Index("ix_sub_events_user_created", "user_id", "created_at"),
        Index("ix_sub_events_provider_event", "provider", "provider_event_id"),
        # Prevent duplicate event records for the same provider webhook
        UniqueConstraint("provider", "provider_event_id", name="uq_sub_event_provider_event"),
    )


class ABExperiment(OrgScopedMixin, Base):
    __tablename__ = "ab_experiments"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True)
    name = Column(String(200), nullable=False)
    variants = Column(JSON)
    status = Column(String(30), default="draft")
    winner_variant = Column(String(120), default="")
    significance = Column(JSON)
    created_at = Column(DateTime, default=utcnow)


class ABExperimentRun(OrgScopedMixin, Base):
    __tablename__ = "ab_experiment_runs"

    id = Column(Integer, primary_key=True, index=True)
    experiment_id = Column(Integer, ForeignKey("ab_experiments.id"), nullable=False)
    variant_name = Column(String(120), nullable=False)
    score = Column(Numeric(18, 8), default=0.0)
    latency_ms = Column(Integer, default=0)
    cost_inr = Column(Numeric(18, 8), default=0.0)
    created_at = Column(DateTime, default=utcnow)


class CostLedger(OrgScopedMixin, Base):
    __tablename__ = "cost_ledger"

    id = Column(Integer, primary_key=True, index=True)
    request_id = Column(String(120), nullable=False, index=True)
    trace_id = Column(String(120), nullable=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True, index=True)
    # Financial invariant: binds this ledger entry to the EXACT subscription row
    # used during reserve_cost.  finalize_cost MUST use this FK, never re-query.
    subscription_id = Column(Integer, ForeignKey("subscriptions.id"), nullable=True, index=True)
    workflow_profile = Column(String(64), nullable=False, default="general", index=True)
    task_status = Column(String(32), nullable=False, default="failed", index=True)

    model_cost_usd = Column(Numeric(18, 8), nullable=False, default=0.0)
    retry_cost_usd = Column(Numeric(18, 8), nullable=False, default=0.0)
    evaluation_cost_usd = Column(Numeric(18, 8), nullable=False, default=0.0)
    cache_miss_impact_usd = Column(Numeric(18, 8), nullable=False, default=0.0)
    total_cost_usd = Column(Numeric(18, 8), nullable=False, default=0.0)

    retry_count = Column(Integer, nullable=False, default=0)
    fallback_used = Column(Boolean, nullable=False, default=False)
    cache_hit = Column(Boolean, nullable=False, default=False)
    failure_reason = Column(String(255), nullable=True)
    cost_breakdown = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=utcnow, index=True)
    # Financial invariant: set exactly once when finalize_cost completes.
    # If NOT NULL, the ledger entry is sealed -- no further mutations allowed.
    finalized_at = Column(DateTime, nullable=True, index=True)

    __table_args__ = (
        UniqueConstraint("org_id", "request_id", name="uq_cost_ledger_org_request"),
        Index("ix_cost_ledger_org_workflow_created", "org_id", "workflow_profile", "created_at"),
        Index(
            "uq_cost_ledger_finalize_once",
            "request_id",
            unique=True,
            postgresql_where=Column("finalized_at").isnot(None),
        ),
    )


class BillingAuditLog(Base):
    __tablename__ = "billing_audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    request_id = Column(String(120), nullable=False, index=True)
    subscription_id = Column(Integer, ForeignKey("subscriptions.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    delta = Column(Integer, nullable=False)
    before_quota = Column(Integer, nullable=False)
    after_quota = Column(Integer, nullable=False)
    event_type = Column(String(50), nullable=False)  # reserve, finalize, cancel
    timestamp = Column(DateTime, default=utcnow, index=True)
    previous_hash = Column(String(64), nullable=True)
    row_hash = Column(String(64), nullable=False, index=True)
    hmac_hash = Column(String(64), nullable=True)  # HMAC-SHA256 keyed hash for tamper evidence


class BillingOutbox(OrgScopedMixin, Base):
    """Durable outbox for cost ledger entries that fail to write to the primary table.
    
    Used as a fallback when the async ledger queue is full or times out.
    Background reconciliation jobs periodically retry entries in this table.
    Ensures cost entries are not lost during pod restarts or database timeouts.
    """
    __tablename__ = "billing_outbox"

    id = Column(Integer, primary_key=True, index=True)
    request_id = Column(String(120), nullable=False, index=True)
    aggregate_type = Column(String(50), nullable=False, default="cost_ledger", server_default="cost_ledger")
    entry_json = Column(JSON, nullable=False)  # serialized CostLedgerEntry or Notification payload
    created_at = Column(DateTime, default=utcnow, index=True)
    # Reconciliation state: NULL = pending, set to timestamp when successfully moved to cost_ledger
    processed_at = Column(DateTime, nullable=True, index=True)
    retry_count = Column(Integer, nullable=False, default=0)
    last_error = Column(String(255), nullable=True)

    __table_args__ = (
        UniqueConstraint("org_id", "request_id", name="uq_billing_outbox_org_request"),
        Index("ix_billing_outbox_pending", "org_id", "processed_at", "created_at"),
    )


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True, index=True)
    org_id = Column(Integer, nullable=True, index=True)
    action = Column(String(120), nullable=False)
    resource_type = Column(String(120), nullable=False)
    resource_id = Column(String(120), default="")
    details = Column(JSON)
    created_at = Column(DateTime, default=utcnow)


class OptimizationAudit(OrgScopedMixin, TenantScopedMixin, Base):
    __tablename__ = "optimization_audit"

    id = Column(Integer, primary_key=True, index=True)
    request_id = Column(String(120), nullable=False, index=True)
    tenant_id = Column(String(36), nullable=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    action = Column(String(80), nullable=False)
    details = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=utcnow, index=True)


class OptimizationAuditLog(OrgScopedMixin, TenantScopedMixin, Base):
    __tablename__ = "optimization_audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    prompt_hash = Column(String(64), nullable=False, index=True)  # SHA-256 hash of input prompt template
    optimizer_variant = Column(String(120), nullable=True)
    routing_choice = Column(String(120), nullable=True)
    output_evaluation_hash = Column(String(64), nullable=True)  # SHA-256 of the output or evaluations
    created_at = Column(DateTime, default=utcnow, index=True)


class BudgetCounter(Base):
    """
    Atomic cost counter -- one row per (org_id, period).

    Used by AtomicCostEnforcer for SELECT FOR UPDATE row-level locking.
    Replaces SUM(cost_ledger) with O(1) reads and serialized writes.
    """
    __tablename__ = "budget_counters"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(String(120), nullable=False, index=True)
    period = Column(String(7), nullable=False, index=True)  # "YYYY-MM"
    usage_usd = Column(Numeric(18, 8), nullable=False, default=0.0)
    version_id = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
    created_at = Column(DateTime, default=utcnow)

    __table_args__ = (
        Index("uq_budget_counter_org_period", "org_id", "period", unique=True),
    )


class BudgetShard(Base):
    """
    Sharded cost counter -- one row per (org_id, period, shard_id, time_bucket).

    Used by ShardedCostEnforcer for contention-free cost accounting.
    Each concurrent request writes to a different shard, eliminating
    hot-row contention entirely.
    """
    __tablename__ = "budget_shards"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(String(120), nullable=False)
    period = Column(String(7), nullable=False)           # "YYYY-MM"
    shard_id = Column(Integer, nullable=False)            # hash(request_id) % N
    time_bucket = Column(String(20), nullable=False)      # "YYYY-MM-DD-HH:MM"
    usage_usd = Column(Numeric(18, 8), nullable=False, default=0.0)
    write_count = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        Index(
            "uq_budget_shard",
            "org_id", "period", "shard_id", "time_bucket",
            unique=True,
        ),
        Index("ix_budget_shard_org_period", "org_id", "period"),
    )


class MemoryEntry(OrgScopedMixin, TenantScopedMixin, Base):
    """
    Long-term memory block for the multi-layer memory system.

    Stores successful/failed prompt pairs alongside quality metadata so the
    MemoryService can retrieve, rank, and decay memories across sessions.

    Embedding column stores a JSON-encoded list of floats (legacy).
    embedding_vec stores a pgvector vector(384) for HNSW-indexed ANN search.
    When pgvector is available, similarity queries use the vector column;
    otherwise falls back to in-process cosine computation.
    """
    __tablename__ = "memory_entries"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    tenant_key = Column(String(100), nullable=True, index=True)

    # Core content
    raw_prompt = Column(Text, nullable=False)            # original user input
    best_prompt = Column(Text, nullable=True)            # optimized output
    status = Column(String(30), nullable=False, default="success", index=True)
    # status: 'success' | 'failure' | 'needs_clarification'

    # Quality signals
    quality_score = Column(Float, nullable=False, default=0.0)   # LLM judge 0-10
    decay_score   = Column(Float, nullable=False, default=1.0)   # 1.0 -> fresh, 0.0 -> stale
    access_count  = Column(Integer, nullable=False, default=0)   # number of times retrieved

    # Semantic layer -- JSON list of floats (embedding vector)
    embedding = Column(JSON, nullable=True)

    # Rich metadata: model, provider, optimization steps, domain, tone …
    extra_meta = Column(JSON, nullable=True)

    # Timestamps
    created_at      = Column(DateTime, default=utcnow, index=True)
    last_accessed_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        Index("ix_memory_entries_user_status", "user_id", "status"),
        Index("ix_memory_entries_org_quality", "org_id", "quality_score"),
    )


@dataclass
class PromptVersion(Base, OrgScopedMixin):
    __tablename__ = "prompt_versions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    version_hash = Column(String(64), unique=True, index=True)  # SHA-256 of (prompt + config)
    
    # Input snapshot
    raw_prompt = Column(Text, nullable=False)
    config_snapshot = Column(JSON, nullable=False)  # model, temperature, provider, etc.
    
    # Output snapshot
    best_prompt = Column(Text)
    result_snapshot = Column(JSON)
    
    # Metadata
    model_name = Column(String(100))
    provider = Column(String(50))
    latency_ms = Column(Integer)
    total_tokens = Column(Integer)
    
    created_at = Column(DateTime, server_default=func.now())


class PromptFeedback(Base, OrgScopedMixin, TenantScopedMixin):
    """Human-in-the-loop feedback on prompt versions (thumbs up/down)."""
    __tablename__ = "prompt_feedback"

    id = Column(Integer, primary_key=True, index=True)
    version_id = Column(String(64), nullable=False, index=True)
    trace_id = Column(String(64), nullable=True, index=True)
    user_id = Column(String(255), nullable=True, index=True)
    rating = Column(String(10), nullable=False)      # "up" | "down"
    comment = Column(Text, nullable=True)
    metadata_json = Column(JSON, nullable=True)
    created_at = Column(DateTime, server_default=func.now())


class SemanticCacheEntry(Base, OrgScopedMixin):
    """pgvector-backed semantic cache entry.

    Replaces the Redis ZSET cache with database-side HNSW similarity search.
    Queries use: SELECT ... ORDER BY embedding <=> query_vec LIMIT 1
    """
    __tablename__ = "semantic_cache_entries"

    id = Column(Integer, primary_key=True, autoincrement=True)
    mode = Column(String(32), nullable=False, default="auto")
    prompt_hash = Column(String(16), nullable=False)
    prompt = Column(Text, nullable=False)
    response = Column(JSON, nullable=False)
    # embedding: vector(384) -- managed by raw SQL in alembic migration
    # (SQLAlchemy doesn't have a native pgvector type without the extension)
    task_type = Column(String(32), default="general")
    output_format = Column(String(64), default="")
    created_at = Column(DateTime, default=utcnow)

    __table_args__ = (
        UniqueConstraint("org_id", "mode", "prompt_hash", name="uq_sem_cache_org_mode_hash"),
        Index("idx_sem_cache_org_mode", "org_id", "mode"),
    )


# ─────────────────────────────────────────────────────────────────────────────
# ENTERPRISE BILLING MODELS — Triple Ledger + Wallet + Reservations
# ─────────────────────────────────────────────────────────────────────────────

class FinancialLedger(Base):
    """
    Source of truth for all real-money movements.

    Every row represents ONE financial event (purchase, refund, subscription
    renewal, chargeback, adjustment).  The composite unique constraint on
    (provider, provider_payment_id) is the DB-level idempotency guard —
    duplicate webhook deliveries simply fail the INSERT and return the existing
    row, preventing double-credit.

    Tax fields follow GST / international VAT requirements:
        hsn_sac_code '998314' = IT / software-as-a-service (SAC code)
        tax_type     'GST'    = domestic B2C (CGST+SGST)
                     'IGST'   = inter-state domestic B2B
                     'VAT'    = EU / UK
                     'EXEMPT' = international export of services
    """
    __tablename__ = "financial_ledger"

    id                  = Column(Integer, primary_key=True, autoincrement=True)
    user_id             = Column(String(255), nullable=False, index=True)
    org_id              = Column(Integer, nullable=True, index=True)

    # Transaction classification
    transaction_type    = Column(String(32), nullable=False)   # purchase | refund | renewal | chargeback | adjustment
    currency            = Column(String(3), nullable=False, default="INR")   # ISO 4217

    # Amounts (stored as Numeric to avoid floating-point drift)
    gross_amount        = Column(Numeric(14, 4), nullable=False)
    gateway_fee         = Column(Numeric(14, 4), nullable=False, default=0)
    net_amount          = Column(Numeric(14, 4), nullable=False)   # gross - gateway_fee - tax_amount

    # Tax fields (GST / VAT / Sales Tax)
    tax_rate            = Column(Numeric(6, 4), nullable=False, default=0)   # e.g. 0.1800 for 18%
    tax_amount          = Column(Numeric(14, 4), nullable=False, default=0)
    tax_type            = Column(String(16), nullable=True)                  # GST | IGST | VAT | SALES_TAX | EXEMPT
    hsn_sac_code        = Column(String(10), nullable=True, default="998314")
    tax_country         = Column(String(2), nullable=True)                   # ISO 3166-1 alpha-2
    tax_region          = Column(String(64), nullable=True)                  # state / province
    customer_gstin      = Column(String(20), nullable=True)                  # B2B GSTIN

    # Invoice
    invoice_number      = Column(String(32), nullable=True, unique=True)     # PI-YYYYMM-000042

    # Gateway / provider reference
    provider            = Column(String(32), nullable=False)                 # razorpay | stripe | manual
    provider_payment_id = Column(String(128), nullable=True)                 # gateway's payment/order ID
    provider_metadata   = Column(JSON, nullable=True)                        # raw webhook payload subset

    # Audit
    created_at          = Column(DateTime, default=utcnow, nullable=False)
    updated_at          = Column(DateTime, default=utcnow, onupdate=utcnow)
    created_by          = Column(String(128), nullable=True)                 # 'webhook:razorpay' | 'admin:uid'

    __table_args__ = (
        # PRIMARY idempotency guard — prevents double-credit from retried webhooks
        UniqueConstraint("provider", "provider_payment_id", name="uq_financial_ledger_provider_payment"),
        Index("idx_financial_ledger_user_created", "user_id", "created_at"),
        Index("idx_financial_ledger_org_type", "org_id", "transaction_type"),
        CheckConstraint("gross_amount >= 0", name="chk_financial_gross_non_negative"),
    )


class EnergyLedger(Base):
    """
    Source of truth for virtual credit (Energy Point) balance.

    Balance = SUM(delta_points) WHERE user_id = :uid
    Positive delta  = credit (purchase, bonus, refund)
    Negative delta  = debit  (inference usage, expiry)

    The idempotency_key unique constraint prevents duplicate debits from
    aggressive VS Code extension retries.  For payment-sourced credits the key
    is '{provider}:{provider_payment_id}'; for request debits it is
    '{user_id}:{client_request_id}'.
    """
    __tablename__ = "energy_ledger"

    id                  = Column(Integer, primary_key=True, autoincrement=True)
    user_id             = Column(String(255), nullable=False, index=True)
    org_id              = Column(Integer, nullable=True, index=True)

    delta_points        = Column(Numeric(18, 6), nullable=False)             # + credit / − debit
    reason              = Column(String(64), nullable=False)                 # purchase_credit | usage_debit | refund_credit | bonus | expiry | admin_adjustment
    description         = Column(String(255), nullable=True)                 # human-readable

    # Cross-references
    related_request_id      = Column(String(128), nullable=True, index=True) # LLM request ID
    related_financial_id    = Column(Integer, ForeignKey("financial_ledger.id", ondelete="SET NULL"), nullable=True)
    reservation_id          = Column(Integer, nullable=True, index=True)     # FK -> energy_reservations.id

    # Idempotency — unique per logical operation
    idempotency_key     = Column(String(255), nullable=False)                # '{provider}:{payment_id}' or '{user_id}:{request_id}'

    # Balance snapshot AFTER this entry (for fast range queries)
    balance_after       = Column(Numeric(18, 6), nullable=True)

    created_at          = Column(DateTime, default=utcnow, nullable=False)

    __table_args__ = (
        # Prevents double-debit / double-credit for the same logical event
        UniqueConstraint("idempotency_key", name="uq_energy_ledger_idempotency"),
        Index("idx_energy_ledger_user_created", "user_id", "created_at"),
        Index("idx_energy_ledger_reason", "reason"),
    )


class UsageEvent(Base):
    """
    Raw inference telemetry — NOT used for billing decisions.

    Every LLM request completion writes one row here for:
        - Analytics and margin reporting
        - Token velocity / abuse detection
        - Per-model cost breakdown dashboards
        - Chargeback defense evidence

    Separated from EnergyLedger so that financial queries stay clean.
    """
    __tablename__ = "usage_events"

    id              = Column(Integer, primary_key=True, autoincrement=True)
    request_id      = Column(String(128), nullable=False)                   # client_request_id
    user_id         = Column(String(255), nullable=False, index=True)
    org_id          = Column(Integer, nullable=True, index=True)

    # Model details
    model           = Column(String(128), nullable=False)
    provider        = Column(String(32), nullable=False)
    route_tier      = Column(String(16), nullable=True)                     # cheap | mid | high
    route_strategy  = Column(String(64), nullable=True)                     # complexity_score=0.72 | mode=architect
    cache_layer_hit = Column(String(32), nullable=True)                     # exact | semantic | org | context | tool | null

    # Token counts
    input_tokens    = Column(Integer, nullable=False, default=0)
    output_tokens   = Column(Integer, nullable=False, default=0)
    cached_tokens   = Column(Integer, nullable=False, default=0)            # prompt cache tokens (Anthropic)
    total_tokens    = Column(Integer, nullable=False, default=0)

    # Cost
    estimated_cost_usd  = Column(Numeric(14, 8), nullable=False, default=0)
    energy_points_used  = Column(Numeric(18, 6), nullable=True)

    # Performance
    latency_ms          = Column(Integer, nullable=True)
    ttfb_ms             = Column(Integer, nullable=True)                    # time-to-first-byte (streaming)
    stream_complete     = Column(Boolean, nullable=False, default=True)

    # Risk
    risk_score          = Column(Integer, nullable=True)                    # 0-100

    created_at          = Column(DateTime, default=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("request_id", name="uq_usage_event_request"),
        Index("idx_usage_event_user_created", "user_id", "created_at"),
        Index("idx_usage_event_model", "model", "provider"),
    )


class Wallet(Base):
    """
    Cached balance snapshot for fast reads.

    IMPORTANT: wallets.cached_balance is NOT the source of truth.
    Source of truth = SELECT SUM(delta_points) FROM energy_ledger WHERE user_id = :uid

    cached_balance is a periodically-reconciled snapshot that allows O(1) reads
    instead of O(N) SUM queries on every request.  The reconciliation job runs
    every 5 minutes and auto-corrects drift.

    available_balance = cached_balance - SUM(active reservations)
    """
    __tablename__ = "wallets"

    id                  = Column(Integer, primary_key=True, autoincrement=True)
    user_id             = Column(String(255), nullable=False, unique=True)
    org_id              = Column(Integer, nullable=True, index=True)

    cached_balance      = Column(Numeric(18, 6), nullable=False, default=0)  # NOT authoritative
    reserved_balance    = Column(Numeric(18, 6), nullable=False, default=0)  # SUM of active holds
    lifetime_purchased  = Column(Numeric(18, 6), nullable=False, default=0)  # total credits ever bought

    last_reconciled_at  = Column(DateTime, nullable=True)                    # when SUM() was last verified
    reconciliation_delta = Column(Numeric(18, 6), nullable=True)             # drift found in last reconciliation
    version             = Column(Integer, nullable=False, default=0)         # optimistic locking

    created_at          = Column(DateTime, default=utcnow, nullable=False)
    updated_at          = Column(DateTime, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        Index("idx_wallet_org", "org_id"),
        CheckConstraint("cached_balance >= 0", name="chk_wallet_balance_non_negative"),
        CheckConstraint("reserved_balance >= 0", name="chk_wallet_reserved_non_negative"),
    )


class EnergyReservation(Base):
    """
    Hold/release pattern for long-running LLM inference.

    Flow:
        1. RESERVE: lock estimated_max_points BEFORE calling the model
           wallet.reserved_balance += estimated_max_points
        2. FINALIZE (success): write actual debit to energy_ledger
           actual_points = real usage, release = estimated - actual
           wallet.reserved_balance -= estimated_max_points
        3. EXPIRE (background): reservations older than expires_at are
           auto-released by the reservation expiry job (every 2 min)

    This prevents overspending: available = cached_balance - reserved_balance
    """
    __tablename__ = "energy_reservations"

    id                  = Column(Integer, primary_key=True, autoincrement=True)
    user_id             = Column(String(255), nullable=False, index=True)
    org_id              = Column(Integer, nullable=True, index=True)

    request_id          = Column(String(128), nullable=False)               # client request ID
    estimated_points    = Column(Numeric(18, 6), nullable=False)            # points locked at start
    actual_points       = Column(Numeric(18, 6), nullable=True)             # set on finalize
    released_points     = Column(Numeric(18, 6), nullable=True)             # estimated - actual

    status              = Column(String(16), nullable=False, default="active")  # active | finalized | expired | cancelled

    created_at          = Column(DateTime, default=utcnow, nullable=False)
    finalized_at        = Column(DateTime, nullable=True)
    expires_at          = Column(DateTime, nullable=False)                  # typically created_at + 5 min

    __table_args__ = (
        UniqueConstraint("request_id", name="uq_energy_reservation_request"),
        Index("idx_reservation_user_status", "user_id", "status"),
        Index("idx_reservation_expires", "expires_at", "status"),           # for expiry job
        CheckConstraint("estimated_points > 0", name="chk_reservation_positive"),
    )


class RiskAssessment(Base):
    """
    Audit trail for risk scoring decisions.

    Every assessed request writes one row so that abuse investigations can
    reconstruct the exact signals that triggered a throttle/ban action.
    risk_score: 0 (clean) → 100 (critical threat)
    action_taken: allow | throttle | captcha | shadow_ban | disable
    """
    __tablename__ = "risk_assessments"

    id              = Column(Integer, primary_key=True, autoincrement=True)
    user_id         = Column(String(255), nullable=False, index=True)
    request_id      = Column(String(128), nullable=True, index=True)

    risk_score      = Column(Integer, nullable=False)                       # 0-100
    risk_factors    = Column(JSON, nullable=True)                           # list of triggered signal names
    action_taken    = Column(String(32), nullable=False)                    # allow | throttle | captcha | shadow_ban | disable

    # Input signals snapshot (for audit reproducibility)
    ip_address          = Column(String(64), nullable=True)
    device_hash         = Column(String(128), nullable=True)
    token_velocity      = Column(Integer, nullable=True)                    # tokens/hour
    hourly_requests     = Column(Integer, nullable=True)
    geo_switching_count = Column(Integer, nullable=True)
    payment_failure_rate = Column(Numeric(5, 4), nullable=True)            # 0.0-1.0
    account_age_days    = Column(Integer, nullable=True)

    created_at      = Column(DateTime, default=utcnow, nullable=False)

    __table_args__ = (
        Index("idx_risk_user_created", "user_id", "created_at"),
        Index("idx_risk_score", "risk_score"),
        CheckConstraint("risk_score >= 0 AND risk_score <= 100", name="chk_risk_score_range"),
    )


class OrgBillingConfig(Base):
    """
    Enterprise seat + usage hybrid billing configuration per organisation.

    Billing models:
        flat       — fixed monthly fee, shared pool for all seats
        per_seat   — base + (seat_count × per_seat_rate)
        hybrid     — flat base + per-seat energy allocation + overage
        usage_only — pure pay-as-you-go (no commitment)
    """
    __tablename__ = "org_billing_configs"

    id                      = Column(Integer, primary_key=True, autoincrement=True)
    org_id                  = Column(Integer, nullable=False, unique=True, index=True)

    billing_model           = Column(String(16), nullable=False, default="flat")  # flat | per_seat | hybrid | usage_only
    seat_count              = Column(Integer, nullable=False, default=1)
    shared_pool_points      = Column(Numeric(18, 6), nullable=False, default=0)   # total org energy pool for period
    energy_per_seat         = Column(Numeric(18, 6), nullable=False, default=0)   # additional energy per seat (hybrid)

    overage_enabled         = Column(Boolean, nullable=False, default=False)
    overage_rate_per_1k     = Column(Numeric(10, 4), nullable=True)               # cost per 1k overage energy points
    overage_cap_points      = Column(Numeric(18, 6), nullable=True)               # hard stop on overage

    billing_contact_email   = Column(String(255), nullable=True)
    po_number               = Column(String(128), nullable=True)                  # purchase order reference
    billing_cycle_day       = Column(Integer, nullable=False, default=1)          # day of month billing resets

    created_at              = Column(DateTime, default=utcnow, nullable=False)
    updated_at              = Column(DateTime, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        CheckConstraint("seat_count >= 1", name="chk_org_billing_seat_positive"),
    )


class InvoiceSequence(Base):
    """
    Atomic sequential invoice number generator.

    Pattern: PI-{YYYY}{MM}-{SEQ:06d}  e.g. PI-202605-000042

    A single row per monthly prefix is locked with SELECT FOR UPDATE to
    guarantee gap-free sequential numbers even under concurrent invoice
    generation.
    """
    __tablename__ = "invoice_sequences"

    id          = Column(Integer, primary_key=True, autoincrement=True)
    prefix      = Column(String(16), nullable=False, unique=True)           # 'PI-202605'
    next_seq    = Column(Integer, nullable=False, default=1)
    updated_at  = Column(DateTime, default=utcnow, onupdate=utcnow)


class Invoice(Base):
    __tablename__ = "invoices"

    id = Column(Integer, primary_key=True, autoincrement=True)
    org_id = Column(String(128), nullable=False, index=True)
    invoice_number = Column(String(32), nullable=False, unique=True)
    currency = Column(String(3), nullable=False)
    gross_amount = Column(Numeric(18, 2), nullable=False)
    tax_rate = Column(Numeric(5, 4), nullable=False)
    tax_amount = Column(Numeric(18, 2), nullable=False)
    tax_type = Column(String(32), nullable=False)
    hsn_sac_code = Column(String(12), nullable=False)
    net_amount = Column(Numeric(18, 2), nullable=False)
    status = Column(String(32), nullable=False, default="draft")
    pdf_url = Column(String(512), nullable=True)
    generated_at = Column(DateTime, nullable=False)
    paid_at = Column(DateTime, nullable=True)
    due_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)

    __table_args__ = (
        UniqueConstraint("invoice_number", name="uq_invoices_invoice_number"),
        Index("ix_invoices_status", "status", "generated_at"),
        Index("ix_invoices_paid_at", "paid_at"),
    )


class FeatureFlag(Base):
    __tablename__ = "feature_flags"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(128), nullable=False, unique=True)
    enabled = Column(Boolean, nullable=False, default=False)
    rollout_percentage = Column(Integer, nullable=False, default=100)
    description = Column(Text, nullable=True)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)
    created_at = Column(DateTime, nullable=False, default=utcnow)

    __table_args__ = (
        UniqueConstraint("name", name="uq_feature_flags_name"),
        Index("ix_feature_flags_enabled", "enabled"),
    )


class WebhookDeliveryLog(Base):
    __tablename__ = "webhook_delivery_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    provider = Column(String(32), nullable=False)
    webhook_id = Column(String(128), nullable=False)
    event_type = Column(String(128), nullable=False)
    payload_hash = Column(String(64), nullable=True)
    signature_valid = Column(Boolean, nullable=False, default=False)
    status_code = Column(Integer, nullable=False)
    delivery_count = Column(Integer, nullable=False, default=1)
    delivered_at = Column(DateTime, nullable=False)
    last_delivered_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)

    __table_args__ = (
        UniqueConstraint("provider", "webhook_id", name="uq_webhook_delivery_provider_id"),
        Index("ix_webhook_delivery_delivered_at", "delivered_at"),
        Index("ix_webhook_delivery_provider", "provider", "delivered_at"),
    )


class ReconciliationAudit(Base):
    __tablename__ = "reconciliation_audit"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(128), nullable=False)
    wallet_cached_balance = Column(BigInteger, nullable=False)
    energy_ledger_sum = Column(BigInteger, nullable=False)
    reserved_balance = Column(BigInteger, nullable=False)
    drift = Column(BigInteger, nullable=False)
    is_drifted = Column(Boolean, nullable=False, default=False)
    checked_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, nullable=False, default=utcnow)

    __table_args__ = (
        Index("ix_reconciliation_audit_user_id", "user_id"),
        Index("ix_reconciliation_audit_is_drifted", "is_drifted", "checked_at"),
        Index("ix_reconciliation_audit_checked_at", "checked_at"),
    )


class UserProviderKey(Base):
    __tablename__ = "user_provider_keys"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    provider_id = Column(String(50), nullable=False)  # 'openai', 'anthropic', 'gemini', 'groq'
    encrypted_key = Column(Text, nullable=False)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        UniqueConstraint("user_id", "provider_id", name="uq_user_provider_key"),
    )


class WorkspaceMemory(Base, OrgScopedMixin, TenantScopedMixin):
    __tablename__ = "workspace_memory"

    id = Column(Integer, primary_key=True, autoincrement=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    key = Column(String(150), nullable=False)
    value = Column(Text, nullable=False)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    workspace = relationship("Workspace")

    __table_args__ = (
        UniqueConstraint("workspace_id", "key", name="uq_workspace_memory_key"),
    )


# ─────────────────────────────────────────────────────────────────────────────
ORG_SCOPED_MODELS = (
    PromptAnalysis,
    UserFeedback,
    Organization,
    Workspace,
    OrganizationMember,
    Subscription,
    UsageRecord,
    ABExperiment,
    ABExperimentRun,
    CostLedger,
    AuditLog,
    OptimizationAudit,
    MemoryEntry,
    PromptVersion,
    PromptFeedback,
    SemanticCacheEntry,
    WorkspaceMemory,
    # Enterprise billing models (org-scoped but not tenant-scoped)
    FinancialLedger,
    EnergyLedger,
    UsageEvent,
    Wallet,
    EnergyReservation,
    RiskAssessment,
    OrgBillingConfig,
    Invoice,
)

# Models that should be tenant-scoped for automatic query filtering.
TENANT_SCOPED_MODELS = ORG_SCOPED_MODELS


def _sync_org_columns(target) -> None:
    org_id = getattr(target, "org_id", None)
    organization_id = getattr(target, "organization_id", None)

    if target.__class__.__name__ == "Organization" and org_id is None and getattr(target, "id", None) is not None:
        target.org_id = target.id
        return
    if organization_id is not None and org_id is None:
        target.org_id = organization_id
    if org_id is not None and hasattr(target, "organization_id") and organization_id is None:
        target.organization_id = org_id


def _sync_tenant_columns(target) -> None:
    # If tenant_id is not set but a tenant_key exists, copy it into tenant_id where possible.
    tenant_id = getattr(target, "tenant_id", None)
    tenant_key = getattr(target, "tenant_key", None)
    if tenant_id is None and tenant_key is not None:
        try:
            # If tenant_key is a UUID string, use it as tenant_id for backward compatibility.
            target.tenant_id = str(tenant_key)
        except Exception:
            target.tenant_id = None


@event.listens_for(Session, "do_orm_execute")
def _enforce_org_scope(execute_state) -> None:
    if execute_state.execution_options.get("skip_org_scope"):
        return
    if not execute_state.is_select:
        return

    session = execute_state.session
    current_org_id = session.info.get("current_org_id")
    current_tenant_id = session.info.get("current_tenant_id")
    if current_org_id is None:
        return

    statement = execute_state.statement
    for model in ORG_SCOPED_MODELS:
        statement = statement.options(
            with_loader_criteria(
                model,
                lambda cls, org_id=current_org_id: cls.org_id == org_id,
                include_aliases=True,
            )
        )
    # Also enforce tenant scoping for tenant-scoped models when available
    if current_tenant_id is not None:
        for model in TENANT_SCOPED_MODELS:
            statement = statement.options(
                with_loader_criteria(
                    model,
                    lambda cls, tid=current_tenant_id: cls.tenant_id == tid,
                    include_aliases=True,
                )
            )
    execute_state.statement = statement


for _model in ORG_SCOPED_MODELS:
    event.listen(_model, "before_insert", lambda mapper, connection, target: _sync_org_columns(target))
    event.listen(_model, "before_update", lambda mapper, connection, target: _sync_org_columns(target))
    # Also sync tenant columns
    event.listen(_model, "before_insert", lambda mapper, connection, target: _sync_tenant_columns(target))
    event.listen(_model, "before_update", lambda mapper, connection, target: _sync_tenant_columns(target))
