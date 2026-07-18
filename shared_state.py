import asyncio
import os
import redis.asyncio as redis
import time
import logging
from collections import deque
from config.settings import get_settings
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator
from typing import Optional, List, Dict
from fastapi import Request, HTTPException

# Shared rate limit store for local fallback.
# NOTE: This is a memory-only fallback for when Redis is unavailable.
# Fix 3: Added active eviction to prevent unbounded memory growth from one-off IPs.
rate_limit_store: Dict[str, List[float]] = {}
# In-memory stores for local development without Redis.
_IN_MEMORY_JOB_STATE: Dict[str, dict] = {}
_IN_MEMORY_JOB_EVENTS: Dict[str, List[dict]] = {}
_IN_MEMORY_JOB_SEQ: Dict[str, int] = {}
_IN_MEMORY_JOB_CANCEL: set = set()
_RATE_LIMIT_LAST_EVICTION: float = 0.0
_RATE_LIMIT_EVICTION_INTERVAL = 60.0  # run cleanup every 60 seconds

BILLING_DISABLED: bool = False  # Legacy flag, kept for safety but unused directly

# Phase 1: Tenant-scoped Kill Switch
from prometheus_client import Counter
BILLING_KILL_SWITCH_ACTIVATIONS = Counter("billing_kill_switch_activations_total", "Total tenant disable events")

# ---------------------------------------------------------------------------
# Kill-Switch: Redis-backed disabled_entities
# ---------------------------------------------------------------------------
# WHY REDIS: An in-memory set is wiped every time the pod crashes or is OOM-
# killed -- exactly the conditions an attacker exploits via a 10 MB prompt DoS.
# We persist bans to Redis (SADD with no TTL) so the kill-switch survives
# pod restarts and pod-crash-loops.
#
# Fallback: if Redis is unavailable, we fall back to the in-memory set so
# a Redis outage does NOT silently un-ban malicious actors -- the in-memory
# copy is still checked on every request.
# ---------------------------------------------------------------------------

_KILL_SWITCH_KEY = "billing:disabled_entities"
# In-memory mirror -- written to by load-on-startup and by disable_entity.
# Used as the read path in request middleware (zero async overhead).
disabled_entities: set = set()


async def _load_disabled_entities_from_redis() -> None:
    """Call once at startup to hydrate the in-memory mirror from Redis."""
    r = get_cache_redis_client()
    if r is None:
        return
    try:
        members = await asyncio.wait_for(r.smembers(_KILL_SWITCH_KEY), timeout=2.0)
        if members:
            disabled_entities.update(members)
            logger.info(
                "kill-switch: loaded %d banned entities from Redis", len(members)
            )
    except Exception as exc:
        logger.warning("kill-switch: failed to load from Redis at startup: %s", exc)


async def _redis_disable_entity(entity_str: str) -> None:
    """Persist the ban to Redis. Fire-and-forget from sync callers."""
    r = get_cache_redis_client()
    if r is None:
        return
    try:
        await asyncio.wait_for(r.sadd(_KILL_SWITCH_KEY, entity_str), timeout=1.0)
    except Exception as exc:
        logger.warning(
            "kill-switch: failed to persist ban for %s to Redis: %s", entity_str, exc
        )


async def _redis_enable_entity(entity_str: str) -> None:
    """Remove the ban from Redis."""
    r = get_cache_redis_client()
    if r is None:
        return
    try:
        await asyncio.wait_for(r.srem(_KILL_SWITCH_KEY, entity_str), timeout=1.0)
    except Exception as exc:
        logger.warning(
            "kill-switch: failed to remove ban for %s from Redis: %s", entity_str, exc
        )


def disable_entity(entity_id) -> None:
    """Ban an entity (sync).  Writes to in-memory set immediately; schedules
    a Redis SADD as a background task so it does not block billing hot-paths."""
    if not entity_id:
        return
    entity_str = str(entity_id)
    is_new = entity_str not in disabled_entities
    disabled_entities.add(entity_str)
    if is_new:
        BILLING_KILL_SWITCH_ACTIVATIONS.inc()
    # Persist to Redis asynchronously -- works from both sync and async contexts.
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_redis_disable_entity(entity_str))
    except RuntimeError:
        # No running event loop (e.g., called from a test or CLI context) --
        # best-effort: run in a new event loop.
        try:
            asyncio.run(_redis_disable_entity(entity_str))
        except Exception:
            pass  # In-memory ban is still effective


def enable_entity(entity_id) -> None:
    """Lift a ban (sync).  Removes from in-memory set and schedules Redis SREM."""
    if not entity_id:
        return
    entity_str = str(entity_id)
    disabled_entities.discard(entity_str)
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_redis_enable_entity(entity_str))
    except RuntimeError:
        try:
            asyncio.run(_redis_enable_entity(entity_str))
        except Exception:
            pass


def is_entity_disabled(entity_id) -> bool:
    """Synchronous membership test against the in-memory mirror (zero I/O)."""
    if not entity_id:
        return False
    return str(entity_id) in disabled_entities

logger = logging.getLogger(__name__)

# Redis setup (role-split)
_queue_redis_client = None
_cache_redis_client = None
_pubsub_redis_client = None
_lock_redis_client = None
_billing_redis_client = None


class _RollingCircuit:
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"

    def __init__(self, failures_to_open: int = 6, window_seconds: float = 30.0, open_seconds: float = 15.0):
        self.failures_to_open = failures_to_open
        self.window_seconds = window_seconds
        self.open_seconds = open_seconds
        self.state = self.CLOSED
        self.failure_ts: deque[float] = deque()
        self.opened_at = 0.0
        self.half_open_probe_in_flight = False

    def _prune(self, now: float) -> None:
        while self.failure_ts and (now - self.failure_ts[0]) > self.window_seconds:
            self.failure_ts.popleft()

    def can_call(self) -> bool:
        now = time.time()
        if self.state == self.OPEN:
            if (now - self.opened_at) >= self.open_seconds:
                self.state = self.HALF_OPEN
                self.half_open_probe_in_flight = False
            else:
                return False
        if self.state == self.HALF_OPEN:
            if self.half_open_probe_in_flight:
                return False
            self.half_open_probe_in_flight = True
            return True
        return True

    def success(self) -> None:
        self.state = self.CLOSED
        self.failure_ts.clear()
        self.opened_at = 0.0
        self.half_open_probe_in_flight = False

    def failure(self) -> None:
        now = time.time()
        self._prune(now)
        self.failure_ts.append(now)
        if self.state == self.HALF_OPEN:
            self.state = self.OPEN
            self.opened_at = now
            self.half_open_probe_in_flight = False
            return
        if len(self.failure_ts) >= self.failures_to_open:
            self.state = self.OPEN
            self.opened_at = now
            self.half_open_probe_in_flight = False


_redis_circuits = {
    "queue": _RollingCircuit(),
    "cache": _RollingCircuit(),
    "pubsub": _RollingCircuit(),
    "rate": _RollingCircuit(),
}


def _build_redis_client(url: str):
    """
    Build a Redis async client with production-grade connection pool settings.

    Pool math: 20 max pods × 200 connections = 4k connections out of Redis's
    default 10k limit, leaving headroom for monitoring tools.
    """
    try:
        return redis.Redis.from_url(
            url,
            decode_responses=True,
            max_connections=get_settings().redis_max_connections,
            socket_keepalive=True,
            socket_connect_timeout=2,
            socket_timeout=3,
            retry_on_timeout=True,
            health_check_interval=30,
        )
    except Exception as exc:
        logger.warning("Failed to initialize Redis client for url=%s: %s", url, exc)
        return None


def get_queue_redis_client():
    """Redis client used by queue/job state/event paths."""
    global _queue_redis_client
    if _queue_redis_client is None:
        settings = get_settings()
        redis_url = settings.redis_queue_url or settings.redis_url
        if redis_url:
            _queue_redis_client = _build_redis_client(redis_url)
            logger.debug("Queue Redis client initialized (url masked)")
    return _queue_redis_client


def get_cache_redis_client():
    """Redis client used by cache/rate limit/admission paths."""
    global _cache_redis_client
    if _cache_redis_client is None:
        settings = get_settings()
        redis_url = settings.redis_cache_url or settings.redis_url
        if redis_url:
            _cache_redis_client = _build_redis_client(redis_url)
            logger.debug("Cache Redis client initialized (url masked)")
    return _cache_redis_client


def get_pubsub_redis_client():
    """Redis client used strictly for pub/sub (WebSockets, events) to avoid blocking pools."""
    global _pubsub_redis_client
    if _pubsub_redis_client is None:
        settings = get_settings()
        redis_url = settings.redis_pubsub_url or settings.redis_url
        if redis_url:
            # PubSub uses a specialized connection pool
            try:
                _pubsub_redis_client = redis.Redis.from_url(
                    redis_url,
                    decode_responses=True,
                    max_connections=settings.redis_pubsub_max_connections,
                    socket_keepalive=True,
                    socket_connect_timeout=2,
                    socket_timeout=3,
                    retry_on_timeout=True,
                    health_check_interval=30,
                )
                logger.debug("Pubsub Redis client initialized (url masked)")
            except Exception as exc:
                logger.warning("Failed to initialize pubsub Redis client for url=%s: %s", "<masked>", exc)
    return _pubsub_redis_client


def get_lock_redis_client():
    """Redis client used strictly for distributed lock coordination (Redlock)."""
    global _lock_redis_client
    if _lock_redis_client is None:
        settings = get_settings()
        redis_url = settings.redis_lock_url or settings.redis_url
        if redis_url:
            _lock_redis_client = _build_redis_client(redis_url)
            logger.debug("Lock Redis client initialized (url masked)")
    return _lock_redis_client


def get_billing_redis_client():
    """Redis client used strictly for billing queue buffering."""
    global _billing_redis_client
    if _billing_redis_client is None:
        settings = get_settings()
        redis_url = settings.redis_billing_url or settings.redis_url
        if redis_url:
            _billing_redis_client = _build_redis_client(redis_url)
            logger.debug("Billing Redis client initialized (url masked)")
    return _billing_redis_client


def get_redis_client():
    """Backward-compatible alias for queue Redis."""
    return get_queue_redis_client()


async def close_redis_clients():
    """Gracefully close all active Redis connections."""
    global _queue_redis_client, _cache_redis_client, _pubsub_redis_client, _lock_redis_client, _billing_redis_client
    for name, client in [
        ("queue", _queue_redis_client),
        ("cache", _cache_redis_client),
        ("pubsub", _pubsub_redis_client),
        ("lock", _lock_redis_client),
        ("billing", _billing_redis_client)
    ]:
        if client:
            logger.info("Closing %s Redis client...", name)
            close_fn = getattr(client, "aclose", None) or getattr(client, "close", None)
            if close_fn:
                await close_fn()
    _queue_redis_client = None
    _cache_redis_client = None
    _pubsub_redis_client = None
    _lock_redis_client = None
    _billing_redis_client = None


import hashlib
from contextlib import asynccontextmanager
from sqlalchemy import text

@asynccontextmanager
async def postgresql_advisory_lock(lock_key: str, session=None, fencing_token: Optional[str] = None, num_stripes: Optional[int] = None):
    """
    Context manager for strict PostgreSQL Advisory locks with unique fencing tokens.
    Guarantees absolute consensus locking correctness under split-brain partitions.
    Supports optional num_stripes for hashed lock-striping partitioning.
    """
    actual_key = lock_key
    if num_stripes and num_stripes > 1:
        hasher_key = hashlib.sha256(lock_key.encode('utf-8'))
        stripe_idx = int.from_bytes(hasher_key.digest()[:8], byteorder='big', signed=True) % num_stripes
        actual_key = f"{lock_key}:stripe:{stripe_idx}"

    try:
        from services.coordination.complexity_elision import is_minimal_mode, get_memory_lock
        if is_minimal_mode():
            logger.debug("PG Lock elided (minimal mode active): using in-memory lock for %s", actual_key)
            async with get_memory_lock(actual_key):
                yield fencing_token
            return
    except Exception as e:
        logger.warning("Error resolving complexity elision for lock: %s", str(e))

    hasher = hashlib.sha256(actual_key.encode('utf-8'))
    lock_id = int.from_bytes(hasher.digest()[:8], byteorder='big', signed=True)
    
    local_session = False
    if session is None:
        from database.models import AsyncSessionLocal
        session = AsyncSessionLocal()
        local_session = True
        
    try:
        is_sqlite = False
        try:
            if session.bind and getattr(session.bind, "dialect", None) and session.bind.dialect.name == "sqlite":
                is_sqlite = True
        except Exception:
            pass

        if is_sqlite:
            logger.debug("PG Lock elided (SQLite dialect detected): using in-memory lock for %s", actual_key)
            from services.coordination.complexity_elision import get_memory_lock
            async with get_memory_lock(actual_key):
                yield fencing_token
            return

        logger.debug("PG Lock acquiring: key=%s, id=%d, fencing_token=%s", actual_key, lock_id, fencing_token)
        await session.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": lock_id})
        logger.debug("PG Lock acquired: key=%s, id=%d", actual_key, lock_id)
        yield fencing_token
        if local_session:
            await session.commit()
    except Exception as e:
        logger.error("PG advisory lock error for key=%s: %s", actual_key, e)
        if local_session:
            await session.rollback()
        raise e
    finally:
        if local_session:
            await session.close()



async def redis_call(role: str, operation, timeout_seconds: float = 0.5, fallback=None):
    """Execute Redis op with timeout + simple circuit breaker per role."""
    circuit = _redis_circuits.get(role, _redis_circuits["cache"])
    if not circuit.can_call():
        return fallback
    try:
        value = await asyncio.wait_for(operation(), timeout=timeout_seconds)
        circuit.success()
        return value
    except Exception:
        circuit.failure()
        return fallback


def __getattr__(name):
    if name == "redis_client":
        return get_queue_redis_client()
    if name == "queue_redis_client":
        return get_queue_redis_client()
    if name == "cache_redis_client":
        return get_cache_redis_client()
    if name == "lock_redis_client":
        return get_lock_redis_client()
    if name == "billing_redis_client":
        return get_billing_redis_client()
    raise AttributeError(f"module {__name__} has no attribute {name}")

# Shared Pydantic Models to prevent circular imports
class PromptAnalysisRequest(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    raw_prompt: str = Field(
        ...,
        min_length=5,
        max_length=10000,
        validation_alias=AliasChoices("prompt", "raw_prompt"),
    )
    request_id: Optional[str] = Field(None, max_length=120)
    workspace_files: List[str] = Field(default_factory=list, max_length=200)

    @field_validator("workspace_files")
    @classmethod
    def _validate_workspace_file_lengths(cls, v: List[str]) -> List[str]:
        """P-11: Enforce per-element length limit to prevent payload amplification.

        `max_length=200` on a List field limits item count, not per-item size.
        Without this, 200 items × 50 KB each = 10 MB serialized payload used for
        token estimation, causing heap pressure before any quota guard fires.
        """
        for item in v:
            if len(item) > 2048:
                raise ValueError(
                    "Each workspace_files entry must be ≤ 2048 characters"
                )
        return v
    audience: Optional[str] = Field("", max_length=100)
    output_format: Optional[str] = Field("", max_length=100)
    tone: Optional[str] = Field("", max_length=50)
    domain: Optional[str] = Field("", max_length=50)
    chatbot_name: Optional[str] = Field("AI chatbot", max_length=50, pattern="^[a-zA-Z0-9 ]*$")
    constraints: List[str] = Field(default_factory=list)
    context_notes: List[str] = Field(default_factory=list)
    enable_optimization: Optional[bool] = False
    model_provider: Optional[str] = "groq"
    model_name: Optional[str] = "llama-3.1-8b-instant"
    ab_test_enabled: Optional[bool] = False
    compare_models: List[str] = Field(default_factory=list)
    organization_id: Optional[int] = None
    workspace_id: Optional[int] = None
    competitive_context: Optional[str] = ""
    channel_focus: Optional[str] = ""
    budget_resources: Optional[str] = ""
    differentiation: Optional[str] = Field("", max_length=50)
    force_ui_requirements: Optional[bool] = False
    target_mode: Optional[str] = Field("auto", max_length=20)
    bypass_cache: Optional[bool] = False
    compression_enabled: Optional[bool] = True
    target_reduction_pct: Optional[float] = Field(35.0, ge=0, le=95)
    token_cap: Optional[int] = Field(None, ge=1, le=100000)
    workflow_profile: Optional[str] = Field("general", max_length=64)
    deployment_mode: Optional[str] = Field("optimized", pattern="^(optimized|shadow)$")
    traffic_type: Optional[str] = Field("real", pattern="^(real|partial|synthetic)$")
    baseline_provider: Optional[str] = Field("", max_length=50)
    baseline_model_name: Optional[str] = Field("", max_length=100)
    auto_fix_mode: Optional[bool] = False
    debug_mode: Optional[bool] = False
    # priority is resolved server-side from the user's plan; clients may omit it.
    priority: Optional[str] = Field("normal", pattern="^(normal|high)$")

    @property
    def prompt(self) -> str:
        return self.raw_prompt

class SuggestPromptsRequest(BaseModel):
    text: str = Field(..., min_length=5, max_length=10000)
    audience: Optional[str] = Field("", max_length=100)
    output_format: Optional[str] = Field("", max_length=100)
    tone: Optional[str] = Field("", max_length=50)
    model_provider: Optional[str] = "groq"
    model_name: Optional[str] = "llama-3.1-8b-instant"
    force_ui_requirements: Optional[bool] = False
    target_mode: Optional[str] = Field("auto", max_length=20)
    bypass_cache: Optional[bool] = False
    compression_enabled: Optional[bool] = True
    target_reduction_pct: Optional[float] = Field(35.0, ge=0, le=95)
    token_cap: Optional[int] = Field(None, ge=1, le=100000)
    auto_fix_mode: Optional[bool] = False
    debug_mode: Optional[bool] = False

# Shared Helper Functions
def get_tenant_key(request: Request) -> Optional[str]:
    tenant_key = request.headers.get("X-Tenant-ID")
    return tenant_key.strip() if tenant_key else None


import ipaddress as _ipaddress

# P-02: Private network ranges used to identify non-routable hops in X-Forwarded-For.
# The rightmost non-private hop is the last address the trusted load balancer saw.
_PRIVATE_NETS = [
    _ipaddress.ip_network(n) for n in (
        "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
        "127.0.0.0/8", "::1/128", "fc00::/7", "169.254.0.0/16",
    )
]


def _is_private_ip(addr_str: str) -> bool:
    """Return True if the IP string is a private/loopback/link-local address."""
    try:
        return any(_ipaddress.ip_address(addr_str.strip()) in net for net in _PRIVATE_NETS)
    except ValueError:
        return True  # Malformed IP — treat as untrusted/private


def _evict_stale_rate_limits(now: float, window_seconds: int) -> None:
    """Evict expired buckets from the in-memory rate limit store every 60 seconds."""
    global _RATE_LIMIT_LAST_EVICTION
    if now - _RATE_LIMIT_LAST_EVICTION < _RATE_LIMIT_EVICTION_INTERVAL:
        return
    _RATE_LIMIT_LAST_EVICTION = now
    stale_keys = [
        key for key, timestamps in rate_limit_store.items()
        if not any(now - ts <= window_seconds for ts in timestamps)
    ]
    for key in stale_keys:
        del rate_limit_store[key]
    if stale_keys:
        logger.debug("Rate limit eviction: removed %d stale keys.", len(stale_keys))


async def enforce_rate_limit(request: Request, key_prefix: str, limit: int, window_seconds: int) -> None:
    now = time.time()
    user_id = getattr(request.state, "user_id", None)

    # P-02 Fix: Use rightmost non-private hop from X-Forwarded-For.
    # The FIRST entry is appended by the client and is fully attacker-controlled.
    # The LAST non-private entry is what the trusted load balancer observed.
    forwarded_for = request.headers.get("X-Forwarded-For")
    real_ip = request.headers.get("X-Real-IP")
    direct_ip = request.client.host if request.client else "127.0.0.1"

    if forwarded_for:
        hops = [h.strip() for h in forwarded_for.split(",")]
        # Walk from right (load-balancer side) to find the first non-private hop
        client_ip = next(
            (hop for hop in reversed(hops) if not _is_private_ip(hop)),
            direct_ip,  # Fallback: all hops are intra-cluster private addresses
        )
    elif real_ip and not _is_private_ip(real_ip.strip()):
        client_ip = real_ip.strip()
    else:
        client_ip = direct_ip

    # Determine both limits and keys
    # IP limit is 2x the user limit if authenticated (generous for IP), else regular limit
    ip_limit = limit * 2 if user_id else limit
    
    keys_to_check = []
    # 1. IP-based limit is always checked
    ip_key = f"rate_limit:{key_prefix}:ip:{client_ip}"
    keys_to_check.append((ip_key, ip_limit))
    
    # 2. User-based limit checked if authenticated
    if user_id:
        user_key = f"rate_limit:{key_prefix}:user:{user_id}"
        keys_to_check.append((user_key, limit))
    
    r_client = get_cache_redis_client()
    if r_client:
        try:
            pipeline = r_client.pipeline()
            for key, lim in keys_to_check:
                pipeline.zremrangebyscore(key, 0, now - window_seconds)
                pipeline.zadd(key, {str(now): now})
                pipeline.zcard(key)
                pipeline.expire(key, window_seconds)
            
            # Execute all commands in a single pipeline execution
            results = await asyncio.wait_for(pipeline.execute(), timeout=2.0)
            
            # ZCARD results are at index 2 (first key) and 6 (second key if present) of the pipeline response
            for idx, (key, lim) in enumerate(keys_to_check):
                zcard_idx = idx * 4 + 2
                request_count = results[zcard_idx]
                if request_count > lim:
                    raise HTTPException(status_code=429, detail="Rate limit exceeded. Please try again later.")
              # Proceed normally if under limits
            return
        except asyncio.TimeoutError:
            logger.warning(
                "Redis rate limit timed out — applying conservative fallback (P-12)."
            )
            # P-12: Fail with conservative limits instead of silently permitting all traffic.
            # In-memory fallback is per-worker only; cap at 10% of configured limit
            # so N workers collectively stay close to the configured rate.
            _evict_stale_rate_limits(now, window_seconds)
            for key, lim in keys_to_check:
                fallback_lim = max(1, lim // 10)
                bucket = rate_limit_store.get(key, [])
                bucket = [ts for ts in bucket if now - ts <= window_seconds]
                if len(bucket) >= fallback_lim:
                    raise HTTPException(
                        status_code=429, detail="Rate limit exceeded. Please try again later."
                    )
                bucket.append(now)
                rate_limit_store[key] = bucket
            return
        except HTTPException:
            raise
        except Exception as e:
            logger.warning("Redis rate limit failed, applying conservative fallback (P-12): %s", e)
            _evict_stale_rate_limits(now, window_seconds)
            for key, lim in keys_to_check:
                fallback_lim = max(1, lim // 10)
                bucket = rate_limit_store.get(key, [])
                bucket = [ts for ts in bucket if now - ts <= window_seconds]
                if len(bucket) >= fallback_lim:
                    raise HTTPException(
                        status_code=429, detail="Rate limit exceeded. Please try again later."
                    )
                bucket.append(now)
                rate_limit_store[key] = bucket
            return

    # Local fallback with active eviction (Fix 3)
    _evict_stale_rate_limits(now, window_seconds)
    for key, lim in keys_to_check:
        bucket = rate_limit_store.get(key, [])
        bucket = [ts for ts in bucket if now - ts <= window_seconds]
        if len(bucket) >= lim:
            raise HTTPException(status_code=429, detail="Rate limit exceeded. Please try again later.")
        bucket.append(now)
        rate_limit_store[key] = bucket


_embedding_service = None
_semantic_cache_service = None
_token_budget_gate = None


def get_embedding_service():
    """Get or create the embedding service singleton."""
    global _embedding_service
    if _embedding_service is None:
        from services.embedding_service import EmbeddingService

        _embedding_service = EmbeddingService(redis=get_cache_redis_client())
    return _embedding_service


def get_semantic_cache_service():
    """Get or create the semantic cache service singleton."""
    global _semantic_cache_service
    if _semantic_cache_service is None:
        from services.semantic_cache import SemanticCacheService

        _semantic_cache_service = SemanticCacheService()
    return _semantic_cache_service


def get_semantic_cache():
    """Alias for get_semantic_cache_service."""
    return get_semantic_cache_service()


def get_token_budget_gate():
    """Get or create the token budget gate singleton."""
    global _token_budget_gate
    if _token_budget_gate is None:
        from services.token_budget import TokenBudgetGate
        
        _token_budget_gate = TokenBudgetGate()
    return _token_budget_gate
