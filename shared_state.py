import asyncio
import os
import redis.asyncio as redis
import time
import logging
from collections import deque
from pydantic import AliasChoices, BaseModel, ConfigDict, Field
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
            max_connections=int(os.getenv("REDIS_MAX_CONNECTIONS", "200")),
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
        redis_url = os.getenv("REDIS_QUEUE_URL") or os.getenv("REDIS_URL")
        if redis_url:
            _queue_redis_client = _build_redis_client(redis_url)
            logger.debug("Queue Redis client initialized (url masked)")
    return _queue_redis_client


def get_cache_redis_client():
    """Redis client used by cache/rate limit/admission paths."""
    global _cache_redis_client
    if _cache_redis_client is None:
        redis_url = os.getenv("REDIS_CACHE_URL") or os.getenv("REDIS_URL")
        if redis_url:
            _cache_redis_client = _build_redis_client(redis_url)
            logger.debug("Cache Redis client initialized (url masked)")
    return _cache_redis_client


def get_pubsub_redis_client():
    """Redis client used strictly for pub/sub (WebSockets, events) to avoid blocking pools."""
    global _pubsub_redis_client
    if _pubsub_redis_client is None:
        redis_url = os.getenv("REDIS_PUBSUB_URL") or os.getenv("REDIS_URL")
        if redis_url:
            # PubSub uses a specialized connection pool
            try:
                _pubsub_redis_client = redis.Redis.from_url(
                    redis_url,
                    decode_responses=True,
                    max_connections=int(os.getenv("REDIS_PUBSUB_MAX_CONNECTIONS", "50")),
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


def get_redis_client():
    """Backward-compatible alias for queue Redis."""
    return get_queue_redis_client()


async def close_redis_clients():
    """Gracefully close all active Redis connections."""
    global _queue_redis_client, _cache_redis_client
    if _queue_redis_client:
        logger.info("Closing queue Redis client...")
        close_fn = getattr(_queue_redis_client, "aclose", None) or getattr(_queue_redis_client, "close", None)
        if close_fn:
            await close_fn()
        _queue_redis_client = None
    if _cache_redis_client:
        logger.info("Closing cache Redis client...")
        close_fn = getattr(_cache_redis_client, "aclose", None) or getattr(_cache_redis_client, "close", None)
        if close_fn:
            await close_fn()
        _cache_redis_client = None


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
    # Use User ID if available, otherwise IP
    user_id = getattr(request.state, "user_id", None)
    client_id = f"user:{user_id}" if user_id else f"ip:{request.client.host}"
    key = f"rate_limit:{key_prefix}:{client_id}"
    
    r_client = get_cache_redis_client()
    if r_client:
        try:
            # Sliding window using Redis sorted sets
            pipeline = r_client.pipeline()
            pipeline.zremrangebyscore(key, 0, now - window_seconds)
            pipeline.zadd(key, {str(now): now})
            pipeline.zcard(key)
            pipeline.expire(key, window_seconds)
            # Add strict timeout to rate limiting to prevent API stalls
            results = await asyncio.wait_for(pipeline.execute(), timeout=2.0)
            
            request_count = results[2]
            if request_count > limit:
                raise HTTPException(status_code=429, detail="Rate limit exceeded. Please try again later.")
            return
        except asyncio.TimeoutError:
            logger.warning("Redis rate limit timed out, falling back to local/permit.")
            pass
        except HTTPException:
            raise
        except Exception as e:
            # Fallback to in-memory for basic local testing
            logger.warning("Redis rate limit failed, falling back to local: %s", e)
            pass

    # Local fallback with active eviction (Fix 3)
    _evict_stale_rate_limits(now, window_seconds)
    bucket = rate_limit_store.get(key, [])
    bucket = [ts for ts in bucket if now - ts <= window_seconds]
    if len(bucket) >= limit:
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
