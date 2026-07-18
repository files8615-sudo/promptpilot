import os
import asyncio
import time
import logging
from typing import Optional, Dict, Any, List
import httpx
import jwt
from jwt import PyJWTError as JWTError
from jwt.algorithms import RSAAlgorithm
import bcrypt
from typing import Tuple
from secure_config import get_secure_config
from services.redis_client_wrapper import get_redis_wrapper
from services.security.capability_tokens import verify_capability_token

logger = logging.getLogger(__name__)

from config.settings import get_settings as _get_settings
_settings = _get_settings()

# JWT Configuration for Supabase
# H-1 FIX: Use Settings exclusively — no os.getenv() fallback that bypasses centralized config.
# If SUPABASE_URL is empty, validate_auth_config() will raise at startup (not silently fail at
# first request). VITE_SUPABASE_ANON_KEY is a frontend-only var and must NEVER be read server-side.
SUPABASE_URL = _settings.supabase_url
JWKS_URL = f"{SUPABASE_URL}/auth/v1/.well-known/jwks.json" if SUPABASE_URL else ""
SUPABASE_JWKS_API_KEY = _settings.supabase_jwks_api_key or _settings.supabase_anon_key
import json as _json  # local alias to avoid shadowing user-space 'json'

JWKS_TTL = _settings.jwks_ttl
JWKS_CACHE_TTL_SECONDS = JWKS_TTL  # backward-compat alias

JWT_AUDIENCES = _settings.jwt_audiences_list
LOCAL_TOKEN_AUDIENCE = os.getenv("LOCAL_TOKEN_AUDIENCE", "prompt-intelligence")  # rarely overridden
ALLOWED_JWT_ALGS = {"RS256", "ES256"}

# ── JWKS Cache — Two-Tier (L1 in-process + L2 Redis) ─────────────────────────
#
# Problem: module-level globals are NOT shared across uvicorn workers, so each
# worker independently fetches JWKS from Supabase, multiplying requests by the
# worker count.  Under key rotation this also means different workers may see
# different KID sets, causing intermittent 401 errors.
#
# Solution: Redis as the shared L2 cache.  Every worker reads from Redis first.
# Only one worker (the one that wins the Redis SET NX lock) fetches from
# Supabase and writes back.  If Redis is unavailable, fall back to per-process
# cache so auth is never blocked by a Redis outage.
#
# L1 (per-process):  30s TTL  — avoids Redis round-trip on hot paths
# L2 (Redis):        JWKS_TTL — shared across all workers
# ─────────────────────────────────────────────────────────────────────────────
_REDIS_JWKS_KEY = "auth:jwks:keys"
_REDIS_JWKS_LOCK_KEY = "auth:jwks:fetch_lock"
_REDIS_LOCK_TIMEOUT = 10  # seconds — max time a worker holds the fetch lock
_L1_TTL = 30              # seconds — per-process hot-cache lifetime

# In-process L1 cache (fallback + hot-path)
_L1_JWKS_CACHE: Optional[List[Any]] = None
_L1_JWKS_CACHE_TIME: float = 0.0

# Force-refresh cooldown — prevents JWKS DoS via random KID flood.
_last_force_refresh: float = 0.0
_FORCE_REFRESH_COOLDOWN: float = 30.0  # seconds

# asyncio lock — prevents thundering-herd within a single process.
_jwks_lock: asyncio.Lock | None = None


def _get_jwks_lock() -> asyncio.Lock:
    global _jwks_lock
    if _jwks_lock is None:
        _jwks_lock = asyncio.Lock()
    return _jwks_lock


def validate_auth_config() -> None:
    """Validate auth-related environment configuration for production safety."""
    if not SUPABASE_URL:
        raise RuntimeError(
            "Auth config invalid: SUPABASE_URL is required for JWKS-based authentication."
        )


async def _redis_get_jwks() -> Optional[List[Any]]:
    """Read JWKS from Redis L2 cache. Returns None if miss or Redis unavailable."""
    try:
        redis = get_redis_wrapper()
        raw = await redis.get(_REDIS_JWKS_KEY)
        if raw:
            return _json.loads(raw)
    except Exception as exc:
        logger.debug("JWKS Redis L2 read skipped: %s", exc)
    return None


async def _redis_set_jwks(keys: List[Any]) -> None:
    """Write JWKS to Redis L2 cache. Silently skips if Redis unavailable."""
    try:
        redis = get_redis_wrapper()
        await redis.setex(_REDIS_JWKS_KEY, JWKS_TTL, _json.dumps(keys))
    except Exception as exc:
        logger.debug("JWKS Redis L2 write skipped: %s", exc)


async def _redis_acquire_fetch_lock() -> bool:
    """Acquire a Redis SET NX lock so only one worker fetches from Supabase."""
    try:
        redis = get_redis_wrapper()
        return bool(await redis.set(
            _REDIS_JWKS_LOCK_KEY, "1",
            nx=True, ex=_REDIS_LOCK_TIMEOUT,
        ))
    except Exception:
        return True  # If Redis is down, allow any worker to fetch


async def _redis_release_fetch_lock() -> None:
    try:
        redis = get_redis_wrapper()
        await redis.delete(_REDIS_JWKS_LOCK_KEY)
    except Exception:
        pass


async def _fetch_from_supabase() -> List[Any]:
    """Fetch JWKS directly from Supabase and return the keys list."""
    request_headers: Dict[str, str] = {}
    if SUPABASE_JWKS_API_KEY:
        request_headers["apikey"] = SUPABASE_JWKS_API_KEY
        request_headers["Authorization"] = f"Bearer {SUPABASE_JWKS_API_KEY}"

    from services.security.ssrf_protection import SSRFSafeAsyncTransport
    async with httpx.AsyncClient(transport=SSRFSafeAsyncTransport(), timeout=5.0) as client:
        res = await client.get(JWKS_URL, headers=request_headers)
        res.raise_for_status()
        return res.json()["keys"]


async def _fetch_jwks_async(force: bool = False) -> List[Any]:
    """Return JWKS keys using a two-tier cache (L1 in-process, L2 Redis).

    Cache strategy
    ──────────────
    1. L1 hit  → return immediately (no Redis, no network)
    2. L2 hit  → populate L1, return
    3. L1/L2 miss (or force=True)
       a. acquire Redis NX lock so only ONE worker fetches from Supabase
       b. fetch, write L2 (Redis) + L1 (process)
       c. release lock
       d. other workers waiting on asyncio.Lock see the refreshed L1/L2

    If Redis is unavailable the function degrades to per-process caching
    (equivalent to the original behaviour) — auth is never blocked.
    """
    global _L1_JWKS_CACHE, _L1_JWKS_CACHE_TIME

    now = time.time()

    # ── L1 fast-path (within-process, no I/O) ───────────────────────────────
    if not force and _L1_JWKS_CACHE and (now - _L1_JWKS_CACHE_TIME < _L1_TTL):
        return _L1_JWKS_CACHE

    # ── Slow path: acquire process-level lock ────────────────────────────────
    async with _get_jwks_lock():
        # Re-check L1 under lock — another coroutine in this worker may have
        # already refreshed while we were waiting.
        now = time.time()
        if not force and _L1_JWKS_CACHE and (now - _L1_JWKS_CACHE_TIME < _L1_TTL):
            return _L1_JWKS_CACHE

        # ── L2 check (Redis, shared across all workers) ──────────────────────
        if not force:
            keys = await _redis_get_jwks()
            if keys:
                _L1_JWKS_CACHE = keys
                _L1_JWKS_CACHE_TIME = now
                logger.debug("JWKS loaded from Redis L2 (%d key(s))", len(keys))
                return keys

        # ── L1+L2 miss (or force) — fetch from Supabase ─────────────────────
        # Acquire Redis distributed lock so only one worker hits Supabase.
        lock_acquired = await _redis_acquire_fetch_lock()
        if not lock_acquired:
            # Another worker is already fetching.  Wait briefly and retry L2.
            await asyncio.sleep(0.5)
            keys = await _redis_get_jwks()
            if keys:
                _L1_JWKS_CACHE = keys
                _L1_JWKS_CACHE_TIME = time.time()
                return keys
            # Redis still empty — fall through and fetch anyway (rare race)

        try:
            keys = await _fetch_from_supabase()
            # Populate both caches
            await _redis_set_jwks(keys)
            _L1_JWKS_CACHE = keys
            _L1_JWKS_CACHE_TIME = time.time()
            logger.info(
                "JWKS refreshed from Supabase and stored in Redis L2: %d key(s)", len(keys)
            )
            return keys
        finally:
            if lock_acquired:
                await _redis_release_fetch_lock()



async def verify_token(token: str):
    """Verify and decode a Supabase JWT. Handles key rotation via force-refresh on unknown kid."""
    try:
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        alg = header.get("alg")

        if not kid or alg not in ALLOWED_JWT_ALGS:
            logger.warning("Rejected token with unsupported header values: kid=%s alg=%s", kid, alg)
            return None

        keys = await _fetch_jwks_async()
        key = next((k for k in keys if k.get("kid") == kid), None)

        # Fix 2: KID miss means possible key rotation event -> force one cache-bypass refresh.
        # Fix 3: Throttle force-refresh to prevent JWKS DoS via random KID flood.
        if key is None:
            global _last_force_refresh
            now_t = time.time()
            if now_t - _last_force_refresh < _FORCE_REFRESH_COOLDOWN:
                logger.warning("JWKS force-refresh throttled (cooldown active) kid=%s", kid)
                return None
            logger.info("JWKS KID miss for kid=%s -- forcing refresh (key rotation?).", kid)
            _last_force_refresh = now_t
            keys = await _fetch_jwks_async(force=True)
            key = next((k for k in keys if k.get("kid") == kid), None)

        if key is None:
            logger.warning("JWKS KID %s not found after refresh. Token rejected.", kid)
            return None

        key_alg = key.get("alg")
        if key_alg and key_alg != alg:
            logger.warning("Rejected token due to alg mismatch for kid=%s token_alg=%s key_alg=%s", kid, alg, key_alg)
            return None

        # P-03: Fail-closed if SUPABASE_URL is not configured.
        # Accepting tokens with issuer=None would allow any RS256 token from any
        # issuer to authenticate — a critical auth bypass in misconfigured environments.
        if not SUPABASE_URL:
            logger.critical(
                "SUPABASE_URL not configured — rejecting all tokens (fail-closed). "
                "Set SUPABASE_URL to your Supabase project URL."
            )
            return None
        issuer = SUPABASE_URL.rstrip("/") + "/auth/v1"

        last_error: Exception | None = None
        
        # Convert JWK dict to PyJWT RSA key
        import json
        pub_key = RSAAlgorithm.from_jwk(json.dumps(key))

        for audience in JWT_AUDIENCES or ["authenticated"]:
            try:
                return jwt.decode(token, pub_key, algorithms=[alg], audience=audience, issuer=issuer)
            except jwt.exceptions.InvalidAudienceError:
                # Wrong audience — try next one in the list
                continue
            except (
                jwt.exceptions.InvalidSignatureError,
                jwt.exceptions.DecodeError,
                jwt.exceptions.ExpiredSignatureError,
                jwt.exceptions.ImmatureSignatureError,
                jwt.exceptions.InvalidIssuedAtError,
                jwt.exceptions.InvalidIssuerError,
            ) as exc:
                # P-09: Hard-reject on cryptographic / structural failures.
                # Retrying against other audiences cannot fix a bad signature or
                # expired token, and swallowing these errors masks attack attempts.
                logger.warning(
                    "Token hard rejection (cryptographic failure, not audience mismatch): "
                    "%s | kid=%s alg=%s",
                    type(exc).__name__, kid, alg,
                )
                return None
            except Exception as exc:
                last_error = exc
                continue

        if last_error is not None:
            raise last_error
        return None
    except Exception as exc:
        logger.error(f"Token verification generic error: {exc}", exc_info=True)
        return None


# create_access_token removed: System now relies solely on Supabase-issued tokens.

async def get_current_user(token: str) -> Optional[str]:
    """Get current user UUID from Supabase JWT token."""
    payload = await verify_token(token)
    if payload is None:
        return None

    user_id: str = payload.get("sub")
    if user_id is None:
        return None

    # Return the Supabase user ID. In the API layer, we can create/fetch a local user record if needed.
    return user_id


async def verify_api_key(api_key: str) -> Tuple[bool, Optional[str]]:
    """Verify an API key. Returns (valid, user_id).

    DEPRECATED: All new callers should use services.auth_service.authenticate_api_key().
    This shim delegates to the canonical DB-backed path (ApiKey table) to eliminate
    the old Redis map and API_KEY_MAP_JSON divergent stores (P1-4).
    """
    if not api_key:
        return False, None

    try:
        from database.models import AsyncSessionLocal
        from services.auth_service import authenticate_api_key as _auth_key
        async with AsyncSessionLocal() as db:
            key_row = await _auth_key(db, api_key)
            if key_row is not None:
                return True, str(key_row.user_id)
    except Exception as exc:
        # G-AUTH-1 FIX: Log at WARNING (not DEBUG) so DB outages are visible
        # in dashboards, and raise 503 so clients know to retry rather than
        # receiving a misleading 401 that implies an invalid key.
        logger.warning(
            "verify_api_key: DB lookup failed — returning 503 to caller. "
            "key_prefix=%s error=%s",
            api_key[:8] if api_key else "N/A",
            type(exc).__name__,
            exc_info=True,
        )
        from fastapi import HTTPException as _HTTPException
        raise _HTTPException(
            status_code=503,
            detail="Auth service temporarily unavailable — please retry",
            headers={"Retry-After": "5"},
        )

    return False, None



def extract_tenant_from_payload(payload: dict) -> Optional[str]:
    """Look for common tenant claims in JWT payloads."""
    for key in ("tenant_id", "tid", "tenant", "org_id", "org", "organization_id"):
        if key in payload and payload.get(key):
            return str(payload.get(key))
    return None


async def get_tenant_from_request(authorization_header: str = None, api_key: str = None, tenant_header: str = None) -> Optional[str]:
    """Determine tenant id from verified server-side sources:
    1. API Key mapping
    2. JWT token claims
    Do NOT trust unverified client-supplied tenant headers.
    """
    cfg = get_secure_config()

    # 1. API Key (Server-side verified)
    if api_key:
        valid, tenant = await verify_api_key(api_key)
        if valid:
            return tenant

    # 2. JWT (Server-side verified)
    if authorization_header and authorization_header.lower().startswith("bearer "):
        token = authorization_header.split(None, 1)[1]
        payload = await verify_token(token)
        if payload:
            tenant = extract_tenant_from_payload(payload)
            if tenant:
                return tenant

        # 2b. Capability token (locally-issued HMAC)
        try:
            cap_payload = verify_capability_token(token)
            if cap_payload:
                tenant = extract_tenant_from_payload(cap_payload)
                if tenant:
                    return tenant
        except Exception:
            pass

    # Reject unverified fallback (client-supplied headers are untrusted)
    return None


def get_password_hash(password: str) -> str:
    """Hash a plain-text password using bcrypt. Used for local stub users only."""
    return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plain-text password against a bcrypt hash. Used for local stub users only."""
    try:
        return bcrypt.checkpw(plain_password.encode('utf-8'), hashed_password.encode('utf-8'))
    except Exception:
        return False
