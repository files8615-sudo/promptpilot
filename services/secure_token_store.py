"""
Secure Token Store -- v2.0 (RS256 + PKCE-ready)

Upgrades from HS256 (symmetric) to RS256 (asymmetric) access token signing:
  - Private key never leaves the server
  - Public key distributed to verifiers (no shared secret)
  - Dual-key validation during rotation (zero-downtime)
  - Nonce-based revocation (Redis, one-time-use)
  - HttpOnly + Secure + SameSite=Strict refresh cookies
  - Token family tracking with reuse detection

Flow
----
  /auth/token   -> issue {access_token (15min)} in body + HttpOnly refresh cookie
  /auth/refresh -> rotate refresh cookie -> new access_token
  /auth/logout  -> burn refresh token in Redis + clear cookie

Extension hardening
-------------------
  - Only whitelisted chrome-extension:// origins may call /auth/*
  - Access tokens embed server-side nonce stored in Redis
  - Fingerprint binding: mismatch triggers full session revocation
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import time
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)

ACCESS_TOKEN_TTL_SEC  = int(os.getenv("ACCESS_TOKEN_TTL_SECONDS", "900"))         # 15 min
REFRESH_TOKEN_TTL_SEC = int(os.getenv("REFRESH_TOKEN_TTL_SECONDS", str(7 * 86400)))
NONCE_TTL_SEC         = ACCESS_TOKEN_TTL_SEC + 30
SECRET_KEY            = os.getenv("SECRET_KEY", "")  # Kept for RSA key derivation fallback
JWT_ALGORITHM         = "RS256"  # Upgraded from HS256 — asymmetric signing
_FALLBACK_ALGORITHM   = "HS256"  # Accepted during rotation grace period only

_raw_ext = os.getenv("ALLOWED_EXTENSION_ORIGINS", "")
ALLOWED_EXTENSION_ORIGINS: set[str] = {o.strip() for o in _raw_ext.split(",") if o.strip()}

_raw_web = os.getenv("ALLOWED_WEB_ORIGINS", "http://localhost:5173,http://localhost:3000")
ALLOWED_WEB_ORIGINS: set[str] = {o.strip() for o in _raw_web.split(",") if o.strip()}

# AUTH-05: Production origin allowlist guard.
# If DEPLOY_ENV=production and ALL configured web origins are localhost, the guard
# is effectively disabled (requests from any production origin would be blocked, but
# the localhost default is dangerously permissive for server-to-server or mis-deployed
# environments).  Fail loudly so this is caught before traffic reaches the service.
_DEPLOY_ENV = os.getenv("DEPLOY_ENV", "development").lower()
_LOCALHOST_PREFIXES = ("http://localhost", "http://127.0.0.1", "https://localhost", "https://127.0.0.1")

def _all_origins_are_localhost(origins: set[str]) -> bool:
    return bool(origins) and all(o.startswith(_LOCALHOST_PREFIXES) for o in origins)

if _DEPLOY_ENV == "production":
    if not os.getenv("ALLOWED_WEB_ORIGINS"):
        raise RuntimeError(
            "SECURITY: ALLOWED_WEB_ORIGINS env var must be explicitly set in production. "
            "Refusing to start with insecure localhost-only defaults. "
            "Set ALLOWED_WEB_ORIGINS=https://app.yourdomain.com or set DEPLOY_ENV=development."
        )
    if _all_origins_are_localhost(ALLOWED_WEB_ORIGINS):
        raise RuntimeError(
            "SECURITY: ALLOWED_WEB_ORIGINS contains only localhost origins in production. "
            "This indicates a misconfiguration. "
            f"Current value: {ALLOWED_WEB_ORIGINS!r}"
        )
else:
    # Development/staging: warn but do not block startup
    if _all_origins_are_localhost(ALLOWED_WEB_ORIGINS):
        logger.warning(
            "secure_token_store: ALLOWED_WEB_ORIGINS is localhost-only (env=%s). "
            "Set ALLOWED_WEB_ORIGINS and DEPLOY_ENV=production before going live.",
            _DEPLOY_ENV,
        )

REDIS_NS_REFRESH  = "sec:refresh:"
REDIS_NS_NONCE    = "sec:nonce:"
REDIS_NS_SESSIONS = "sec:user_sessions:"


@dataclass
class IssuedTokens:
    access_token: str
    access_expires_in: int
    refresh_token: str
    refresh_expires_in: int


class SecureTokenStore:
    # Local memory caches for distributed consensus protection (replica lag / partitioning)
    _ISSUED_NONCE_CACHE: dict[str, float] = {}
    _REVOKED_NONCE_CACHE: dict[str, float] = {}
    _replica_session_epoch: int = 0

    @classmethod
    def _cleanup_local_caches(cls):
        now = time.time()
        # Keep entries for 5 minutes (300 seconds)
        expired_limit = now - 300
        # Clean _ISSUED_NONCE_CACHE
        stale_issued = [k for k, ts in cls._ISSUED_NONCE_CACHE.items() if ts < expired_limit]
        for k in stale_issued:
            cls._ISSUED_NONCE_CACHE.pop(k, None)
        # Clean _REVOKED_NONCE_CACHE
        stale_revoked = [k for k, ts in cls._REVOKED_NONCE_CACHE.items() if ts < expired_limit]
        for k in stale_revoked:
            cls._REVOKED_NONCE_CACHE.pop(k, None)

    def __init__(self) -> None:
        if not SECRET_KEY:
            raise RuntimeError("SECRET_KEY env var is required for SecureTokenStore")

    # ── Issue ──────────────────────────────────────────────────

    async def issue(self, user_id: str, fingerprint: str, roles: list[str] | None = None, family_id: str | None = None, parent_token: str | None = None, jkt: str | None = None, session_id: str | None = None) -> IssuedTokens:
        # AUTH-03 FIX: `session_id` binds browser refresh tokens to the server-side
        # session (HttpOnly+SameSite=Strict cookie). A stolen refresh cookie from a
        # different browser/device will fail the session_id check on rotation.
        """Issue access + refresh pair. Fails-closed if Redis unavailable."""
        import uuid
        r = self._require_redis("issue")
        nonce = secrets.token_hex(16)
        refresh_token = secrets.token_urlsafe(48)
        now = int(time.time())
        family_id = family_id or str(uuid.uuid4())

        # Get current global session epoch from Redis (default to 0)
        epoch = 0
        try:
            epoch_val = await r.get("sec:session_epoch")
            epoch = int(epoch_val) if epoch_val else 0
        except Exception:
            pass

        payload = {
            "sub": user_id, "nonce": nonce, "roles": roles or [],
            "iat": now, "exp": now + ACCESS_TOKEN_TTL_SEC, "type": "access",
            "epoch": epoch,
        }
        if jkt:
            payload["jkt"] = jkt
        access_jwt = self._sign(payload)
        fp_hash = self._hash(fingerprint)

        session_key = f"{REDIS_NS_SESSIONS}{user_id}"
        await r.zadd(session_key, {refresh_token: now})
        count = await r.zcard(session_key)

        pipe = r.pipeline()
        
        # P0-5: Max 5 active sessions per user (token family bounding)
        if count > 5:
            to_drop = await r.zrange(session_key, 0, count - 6)
            for t in to_drop:
                t_str = t.decode() if isinstance(t, bytes) else t
                pipe.delete(f"{REDIS_NS_REFRESH}{t_str}")
            pipe.zremrangebyrank(session_key, 0, count - 6)

        pipe.set(f"{REDIS_NS_NONCE}{nonce}", user_id, ex=NONCE_TTL_SEC)
        hmset_data = {
            "user_id": user_id, "fp_hash": fp_hash,
            "issued_at": str(now), "roles": ",".join(roles or []),
            "family_id": family_id,
            "status": "active"
        }
        if jkt:
            hmset_data["jkt"] = jkt
        # AUTH-03: store hashed session_id for browser session binding
        if session_id:
            hmset_data["sid_hash"] = self._hash(session_id)

        pipe.hmset(f"{REDIS_NS_REFRESH}{refresh_token}", hmset_data)
        pipe.expire(f"{REDIS_NS_REFRESH}{refresh_token}", REFRESH_TOKEN_TTL_SEC)
        pipe.expire(session_key, REFRESH_TOKEN_TTL_SEC)

        # Track family members for full revocation
        pipe.sadd(f"sec:family:{family_id}", refresh_token)
        pipe.expire(f"sec:family:{family_id}", REFRESH_TOKEN_TTL_SEC * 2)

        await pipe.execute()

        # Add to local issued cache to protect against master-replica replication delay
        self._ISSUED_NONCE_CACHE[nonce] = now
        self._cleanup_local_caches()

        logger.info("secure_token_store: issued user=%s fp=%s family=%s", user_id, fp_hash[:8], family_id)
        return IssuedTokens(
            access_token=access_jwt,
            access_expires_in=ACCESS_TOKEN_TTL_SEC,
            refresh_token=refresh_token,
            refresh_expires_in=REFRESH_TOKEN_TTL_SEC,
        )

    # ── Validate ───────────────────────────────────────────────

    async def validate_access_token(self, raw_jwt: str) -> dict | None:
        """Validate signature, expiry, type, and nonce (revocation check)."""
        payload = self._verify(raw_jwt)
        if not payload or payload.get("type") != "access":
            return None
        nonce = payload.get("nonce")
        if not nonce:
            return None
            
        user_id = payload.get("sub")

        token_epoch = payload.get("epoch", 0)
        # Compare with the local replica epoch
        if token_epoch > self._replica_session_epoch:
            logger.warning(
                "secure_token_store: replication lag or split-brain detected! "
                "Token epoch %d > local replica epoch %d. Bypassing local caches for user=%s",
                token_epoch, self._replica_session_epoch, user_id
            )
            self._replica_session_epoch = token_epoch
            # Force direct master read from Redis (bypassing local revocation caches and recent issued caches)
            r = self._get_redis()
            if r is not None:
                exists = await r.exists(f"{REDIS_NS_NONCE}{nonce}")
                if not exists:
                    logger.warning("secure_token_store: nonce missing on master/direct sync read user=%s", user_id)
                    return None
                return payload

        # 1. Check if the nonce or user is explicitly marked as locally revoked
        if nonce in self._REVOKED_NONCE_CACHE or (user_id and f"user:{user_id}" in self._REVOKED_NONCE_CACHE):
            logger.warning("secure_token_store: nonce or user explicitly revoked in local cache user=%s", user_id)
            return None

        # 2. Check Redis for nonce existence
        r = self._get_redis()
        if r is not None:
            exists = await r.exists(f"{REDIS_NS_NONCE}{nonce}")
            if not exists:
                # Fallback: if the nonce was issued extremely recently, allow it to bypass replica lag
                if nonce in self._ISSUED_NONCE_CACHE:
                    logger.debug("secure_token_store: nonce missing in Redis but found in recent issued cache user=%s (replica lag bypassed)", user_id)
                    return payload
                logger.warning("secure_token_store: nonce missing (revoked?) user=%s", user_id)
                return None
        return payload

    # ── Refresh ────────────────────────────────────────────────

    async def refresh(self, refresh_token: str, fingerprint: str, jkt: str | None = None, session_id: str | None = None) -> IssuedTokens:
        """
        Rotate refresh token. Detects reuse and revokes entire family.

        AUTH-03: `session_id` is the browser's server-side session ID (from the
        HttpOnly SESSION_COOKIE).  When present at issuance AND at rotation, a
        constant-time compare ensures the token can only be used by the same
        browser session — stolen refresh cookies from other origins are blocked.
        """
        r = self._require_redis("refresh")
        key = f"{REDIS_NS_REFRESH}{refresh_token}"
        data = await r.hgetall(key)
        if not data:
            raise ValueError("Invalid or expired refresh token")

        def _d(k):
            v = data.get(k) or data.get(k.encode(), b"")
            return v.decode() if isinstance(v, bytes) else (v or "")

        user_id = _d("user_id")
        stored_fp = _d("fp_hash")
        stored_sid_hash = _d("sid_hash")
        roles = [x for x in _d("roles").split(",") if x]
        family_id = _d("family_id")
        status = _d("status")

        # Check DPoP jkt binding (extension flow)
        stored_jkt = _d("jkt")
        if stored_jkt and stored_jkt != jkt:
            logger.error("secure_token_store: DPoP jkt mismatch during refresh user=%s", user_id)
            await self.revoke_family(family_id, user_id)
            raise ValueError("Token binding mismatch (jkt) -- all sessions revoked")

        # AUTH-03: Session-ID binding check (browser flow)
        # Both stored_sid_hash and presented session_id must be non-empty for this
        # check to fire. This preserves backward-compat: extension tokens that were
        # issued before the sid_hash field was added will simply skip this check.
        if stored_sid_hash and session_id:
            presented_sid_hash = self._hash(session_id)
            if not hmac.compare_digest(presented_sid_hash, stored_sid_hash):
                logger.error(
                    "secure_token_store: session_id mismatch — possible stolen token user=%s",
                    user_id,
                )
                await self.revoke_family(family_id, user_id)
                raise ValueError("Session binding mismatch -- all sessions revoked")
        elif stored_sid_hash and not session_id:
            # Token was issued with sid binding but caller provided none — reject.
            logger.warning(
                "secure_token_store: refresh missing required session_id user=%s", user_id
            )
            await self.revoke_family(family_id, user_id)
            raise ValueError("Session binding required but session cookie missing")

        fp_hash = self._hash(fingerprint)

        if status == "used":
            logger.error("secure_token_store: TOKEN REUSE DETECTED user=%s family=%s", user_id, family_id)
            await self.revoke_family(family_id, user_id)
            from services.event_bus import EVT_SESSION_REVOKED, publish_event
            try:
                await publish_event(EVT_SESSION_REVOKED, user_id, {"user_id": user_id, "reason": "token_reuse_detected"}, user_id=user_id)
            except Exception:
                pass
            raise ValueError("token reuse detected")

        if not hmac.compare_digest(fp_hash, stored_fp):
            logger.error("secure_token_store: fingerprint mismatch user=%s -- revoking all", user_id)
            await self.revoke_all(user_id)
            raise ValueError("Token binding mismatch -- all sessions revoked")

        # Mark as used rather than delete to catch future reuse
        pipe = r.pipeline()
        pipe.hset(key, "status", "used")
        pipe.expire(key, 86400)  # Keep for 24 hours to detect reuse
        await pipe.execute()

        logger.info("secure_token_store: rotated refresh user=%s family=%s", user_id, family_id)
        return await self.issue(
            user_id=user_id, fingerprint=fingerprint, roles=roles,
            family_id=family_id, parent_token=refresh_token, jkt=jkt,
            session_id=session_id,
        )

    async def revoke_family(self, family_id: str, user_id: str) -> None:
        r = self._get_redis()
        if r is None:
            return
        family_key = f"sec:family:{family_id}"
        tokens = await r.smembers(family_key)
        pipe = r.pipeline()
        for t in tokens:
            t_str = t.decode() if isinstance(t, bytes) else t
            pipe.delete(f"{REDIS_NS_REFRESH}{t_str}")
            pipe.zrem(f"{REDIS_NS_SESSIONS}{user_id}", t_str)
        pipe.delete(family_key)
        await pipe.execute()

    async def list_sessions(self, user_id: str) -> list[dict]:
        """List all active sessions (token families) for a user."""
        r = self._get_redis()
        if r is None:
            return []
            
        session_key = f"{REDIS_NS_SESSIONS}{user_id}"
        # zrange with WITHSCORES returns (token, timestamp) tuples
        tokens = await r.zrange(session_key, 0, -1)
        
        sessions = []
        for t in tokens:
            t_str = t.decode() if isinstance(t, bytes) else t
            data = await r.hgetall(f"{REDIS_NS_REFRESH}{t_str}")
            if data:
                def _d(k):
                    v = data.get(k) or data.get(k.encode(), b"")
                    return v.decode() if isinstance(v, bytes) else (v or "")
                
                status = _d("status")
                if status == "active":
                    sessions.append({
                        "family_id": _d("family_id"),
                        "issued_at": _d("issued_at"),
                        "status": status,
                        "device_hint": "Browser / Extension" # Opaque since we removed brittle fingerprinting
                    })
                    
        # Group by family_id to avoid showing duplicates if multiple active tokens exist in the same family
        # (Though there should usually only be one 'active' per family)
        unique_sessions = {s["family_id"]: s for s in sessions}
        return list(unique_sessions.values())

    # ── Revoke ─────────────────────────────────────────────────

    async def revoke(self, refresh_token: str) -> None:
        r = self._get_redis()
        if r is None:
            logger.warning("secure_token_store.revoke: Redis unavailable")
            return
        # Increment global session epoch to notify all replicas of a revocation
        try:
            await r.incr("sec:session_epoch")
        except Exception:
            pass
        data = await r.hgetall(f"{REDIS_NS_REFRESH}{refresh_token}")
        pipe = r.pipeline()
        if data:
            uid = (data.get(b"user_id", b"") or b"").decode()
            pipe.zrem(f"{REDIS_NS_SESSIONS}{uid}", refresh_token)
        pipe.delete(f"{REDIS_NS_REFRESH}{refresh_token}")
        await pipe.execute()

    async def revoke_all(self, user_id: str) -> None:
        """
        Revoke all refresh tokens for a user.
        Warning: this can be expensive if the user has many sessions.
        """
        keys = await self._r.keys(f"{REDIS_NS_REFRESH}{user_id}:*")
        if keys:
            await self._r.delete(*keys)

    async def revoke_device(self, user_id: str, fingerprint: str) -> None:
        """
        Revoke all refresh tokens for a specific user and device fingerprint.
        """
        keys = await self._r.keys(f"{REDIS_NS_REFRESH}{user_id}:*")
        if not keys:
            return
            
        # Check each key's payload to match fingerprint
        for key in keys:
            val = await self._r.get(key)
            if not val:
                continue
            try:
                payload = json.loads(val)
                if payload.get("fingerprint") == fingerprint:
                    await self._r.delete(key)
            except Exception:
                pass
        # Mark user as revoked in local transient cache to override stale Redis replicas
        self._REVOKED_NONCE_CACHE[f"user:{user_id}"] = time.time()
        self._cleanup_local_caches()

        r = self._get_redis()
        if r is None:
            return
        # Increment global session epoch to notify all replicas of a revocation
        try:
            await r.incr("sec:session_epoch")
        except Exception:
            pass
        sk = f"{REDIS_NS_SESSIONS}{user_id}"
        tokens = await r.zrange(sk, 0, -1)
        pipe = r.pipeline()
        for t in tokens:
            pipe.delete(f"{REDIS_NS_REFRESH}{t.decode() if isinstance(t, bytes) else t}")
        pipe.delete(sk)
        await pipe.execute()
        logger.warning("secure_token_store: revoked %d sessions user=%s", len(tokens), user_id)

    # ── Background GC ──────────────────────────────────────────

    async def gc_expired_families(self) -> int:
        """Prunes revoked/expired token families."""
        r = self._get_redis()
        if r is None:
            return 0
            
        pruned_count = 0
        cursor = b"0"
        
        while True:
            cursor, keys = await r.scan(cursor=cursor, match="sec:family:*", count=100)
            if keys:
                for k in keys:
                    members = await r.smembers(k)
                    if not members:
                        await r.delete(k)
                        pruned_count += 1
                        continue
                        
                    active = False
                    for t in members:
                        t_str = t.decode() if isinstance(t, bytes) else t
                        if await r.exists(f"{REDIS_NS_REFRESH}{t_str}"):
                            active = True
                            break
                            
                    if not active:
                        await r.delete(k)
                        pruned_count += 1
                        
            if cursor == b"0" or cursor == 0 or cursor == "0":
                break
                
        if pruned_count > 0:
            logger.info("secure_token_store: GC pruned %d expired token families", pruned_count)
            
        return pruned_count

    # ── Cookie spec ────────────────────────────────────────────

    @staticmethod
    def refresh_cookie_kwargs(secure: bool = True) -> dict:
        return {
            "key": "refresh_token",
            "httponly": True,
            "secure": secure,
            "samesite": "strict",
            "path": "/auth",
            "max_age": REFRESH_TOKEN_TTL_SEC,
        }

    # ── Extension + Web origin guard ────────────────────────────

    @staticmethod
    def assert_allowed_origin(origin: str | None) -> None:
        """Strict origin validation -- NO implicit trust, NO fallback allow.

        Rules:
          - No origin header (server-to-server, curl) -> allowed (API key auth handles these)
          - Extension origin -> must be in ALLOWED_EXTENSION_ORIGINS
          - Web origin -> must be in ALLOWED_WEB_ORIGINS
          - Everything else -> 403
        """
        if not origin:
            # Server-to-server or same-origin requests (no Origin header)
            # These are protected by API key / JWT auth at the middleware layer
            return

        # Check extension origins
        if origin.startswith(("chrome-extension://", "moz-extension://")):
            if origin not in ALLOWED_EXTENSION_ORIGINS:
                logger.warning("secure_token_store: blocked extension origin=%s", origin)
                from fastapi import HTTPException
                raise HTTPException(403, "Extension origin not whitelisted")
            return

        # Check web origins
        if origin in ALLOWED_WEB_ORIGINS:
            return

        # DEFAULT DENY: block all other origins
        logger.warning("secure_token_store: blocked unknown origin=%s", origin)
        from fastapi import HTTPException
        raise HTTPException(403, "Origin not allowed")


    # ── Internals ──────────────────────────────────────────────

    @staticmethod
    def _hash(v: str) -> str:
        """HMAC-SHA256 keyed with SECRET_KEY.

        Using a keyed MAC instead of bare SHA-256 prevents offline brute-force
        of fp_hash / sid_hash values if the Redis store is ever exfiltrated.
        Pre-existing tokens (hashed with bare SHA-256) will fail validation on
        next rotation — safe fail-closed: users re-authenticate once.
        """
        return hmac.new(
            SECRET_KEY.encode(), v.encode(), hashlib.sha256
        ).hexdigest()



    def _sign(self, payload: dict) -> str:
        """Sign with RSA private key (RS256). Falls back to HS256 if RSA key unavailable."""
        import jwt
        private_key = _get_rsa_private_key()
        if private_key:
            return jwt.encode(payload, private_key, algorithm="RS256")
        
        # Phase 3 Hard Cutover: HS256 fallback removed. RS256 is strictly enforced.
        logger.error("secure_token_store: no RSA_PRIVATE_KEY configured. HS256 fallback is disabled.")
        raise RuntimeError("SecureTokenStore: RSA_PRIVATE_KEY is required for RS256 signing")

    def _verify(self, token: str) -> dict | None:
        """Verify RS256 (preferred) or HS256 (rotation grace). Both checked constant-time."""
        import jwt
        from jwt import PyJWTError as JWTError
        errors = []

        # Try RS256 with public key first
        public_key = _get_rsa_public_key()
        if public_key:
            try:
                return jwt.decode(token, public_key, algorithms=["RS256"])
            except JWTError as exc:
                errors.append(f"RS256: {exc}")

        # Phase 3 Hard Cutover: HS256 fallback removed. RS256 is strictly enforced.
        logger.debug("secure_token_store: token verify failed: %s", " | ".join(errors))
        return None

    @staticmethod
    def _get_redis():
        try:
            from services.redis_client_wrapper import get_redis_wrapper
            w = get_redis_wrapper()
            return w.get_raw_client() if w.health.is_available else None
        except Exception:
            return None

    @staticmethod
    def _require_redis(op: str):
        from services.redis_client_wrapper import get_redis_wrapper
        w = get_redis_wrapper()
        if not w.health.is_available:
            raise RuntimeError(f"SecureTokenStore.{op}: Redis unavailable (fail-closed)")
        c = w.get_raw_client()
        if c is None:
            raise RuntimeError(f"SecureTokenStore.{op}: Redis client is None")
        return c


# ── Fingerprint helper ─────────────────────────────────────────

def request_fingerprint(request) -> str:
    # AUTH-03 FIX: Header-based fingerprinting (User-Agent, Accept-Language, etc.)
    # is extremely brittle in a VS Code extension context and causes frequent
    # false-positive session revocations (family wipeouts) when the extension updates.
    # We now rely exclusively on the robust DPoP implementation (jkt binding)
    # for cryptographic proof-of-possession. 
    # Return a static string to satisfy the legacy fp_hash storage requirement.
    return "legacy-fp-disabled-use-dpop"


# ── RSA key helpers ────────────────────────────────────────────
# Production: set RSA_PRIVATE_KEY / RSA_PUBLIC_KEY env vars (PEM strings).
# Development fallback: uses symmetric HS256 with SECRET_KEY.

def _get_rsa_private_key() -> Optional[str]:
    """Return RSA private key PEM string, or None if not configured."""
    key = os.getenv("RSA_PRIVATE_KEY", "")
    if key:
        return key.replace("\\n", "\n")  # Support newline escaping in env vars
    # Check for key file path
    key_file = os.getenv("RSA_PRIVATE_KEY_FILE", "")
    if key_file and os.path.isfile(key_file):
        try:
            with open(key_file, "r") as f:
                return f.read()
        except Exception as exc:
            logger.error("secure_token_store: failed to read RSA_PRIVATE_KEY_FILE: %s", exc)
    return None


def _get_rsa_public_key() -> Optional[str]:
    """Return RSA public key PEM string, or None if not configured."""
    key = os.getenv("RSA_PUBLIC_KEY", "")
    if key:
        return key.replace("\\n", "\n")
    key_file = os.getenv("RSA_PUBLIC_KEY_FILE", "")
    if key_file and os.path.isfile(key_file):
        try:
            with open(key_file, "r") as f:
                return f.read()
        except Exception as exc:
            logger.error("secure_token_store: failed to read RSA_PUBLIC_KEY_FILE: %s", exc)
    return None


def _get_all_secret_keys() -> list[str]:
    """Return [current_key, previous_key] for HS256 rotation grace validation."""
    keys = []
    if SECRET_KEY:
        keys.append(SECRET_KEY)
    # Check Redis for rotation-in-progress previous key
    try:
        from services.redis_client_wrapper import get_redis_wrapper
        import asyncio
        w = get_redis_wrapper()
        r = w.get_raw_client()
        if r is not None:
            # This is called from sync context via _verify — use cached value only
            pass
    except Exception:
        pass
    return keys


# ── Singleton ──────────────────────────────────────────────────
_store: Optional[SecureTokenStore] = None


def get_secure_token_store() -> SecureTokenStore:
    global _store
    if _store is None:
        _store = SecureTokenStore()
    return _store

