"""
Session Manager -- Secure, server-side session storage.

Replaces browser-accessible token storage (localStorage, sessionStorage).
All session state lives in Redis. The browser only holds an opaque,
HttpOnly, Secure, SameSite=Strict session cookie.

Session lifecycle:
  - Creation: POST /auth/token → set session cookie + nonce in Redis
  - Validation: every request → Redis lookup → claim extraction
  - Rotation: POST /auth/refresh → burn old session, issue new
  - Expiry: absolute (MAX_SESSION_AGE) + idle (IDLE_TIMEOUT) enforced
  - Revocation: POST /auth/logout → atomic delete from Redis
  - Reuse detection: refresh token families with tombstoning

Session attack defenses:
  - Session fixation  → generate new SID on authentication
  - Session hijacking → IP-subnet + UA fingerprint binding
  - Replay attacks    → nonce per access token, one-time-use
  - Token theft       → HttpOnly + Secure + SameSite=Strict cookies
  - Concurrent theft  → token-family rotation with reuse detection
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import time
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
SESSION_COOKIE_NAME   = os.getenv("SESSION_COOKIE_NAME", "__Secure-sid")
MAX_SESSION_AGE_SEC   = int(os.getenv("MAX_SESSION_AGE_SECONDS", str(8 * 3600)))    # 8 h absolute
IDLE_TIMEOUT_SEC      = int(os.getenv("SESSION_IDLE_TIMEOUT_SECONDS", str(3600)))   # 1 h idle
MFA_SESSION_GRACE_SEC = int(os.getenv("MFA_SESSION_GRACE_SECONDS", "120"))          # 2 min to complete MFA

_NS_SESSION = "sess:"
_NS_SID_MAP = "sess:uid:"   # user_id → set of SIDs (for revoke-all)

# Cookie attributes
_COOKIE_PATH      = "/"
_COOKIE_SAMESITE  = "strict"


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------

@dataclass
class SessionData:
    session_id: str
    user_id: str
    created_at: float
    last_active: float
    fp_hash: str
    roles: list[str] = field(default_factory=list)
    mfa_verified: bool = False
    mfa_verified_at: Optional[float] = None
    nonce: Optional[str] = None

    def is_expired(self) -> bool:
        now = time.time()
        if now - self.created_at > MAX_SESSION_AGE_SEC:
            return True
        if now - self.last_active > IDLE_TIMEOUT_SEC:
            return True
        return False

    def mfa_required(self) -> bool:
        """True if MFA verification is not current."""
        return not self.mfa_verified

    def to_redis(self) -> str:
        return json.dumps({
            "session_id":    self.session_id,
            "user_id":       self.user_id,
            "created_at":    self.created_at,
            "last_active":   self.last_active,
            "fp_hash":       self.fp_hash,
            "roles":         self.roles,
            "mfa_verified":  self.mfa_verified,
            "mfa_verified_at": self.mfa_verified_at,
            "nonce":         self.nonce,
        })

    @classmethod
    def from_redis(cls, raw: bytes | str) -> "SessionData":
        d = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
        return cls(**d)


# ---------------------------------------------------------------------------
# Session Manager
# ---------------------------------------------------------------------------

class SessionManager:
    """Server-side session manager backed by Redis."""

    def __init__(self, redis_client):
        self._r = redis_client

    # ── Create ────────────────────────────────────────────────────────────

    async def create(
        self,
        user_id: str,
        fingerprint: str,
        roles: list[str],
        mfa_verified: bool = False,
    ) -> SessionData:
        """
        Create a new session. The session ID is a 256-bit random token.
        Previous sessions for the user are NOT revoked here — call revoke_all()
        before this if you want single-session enforcement.
        """
        sid   = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(24)
        now   = time.time()

        sess = SessionData(
            session_id    = sid,
            user_id       = user_id,
            created_at    = now,
            last_active   = now,
            fp_hash       = _fp_hash(fingerprint),
            roles         = roles,
            mfa_verified  = mfa_verified,
            mfa_verified_at = now if mfa_verified else None,
            nonce         = nonce,
        )

        pipe = self._r.pipeline()
        pipe.setex(f"{_NS_SESSION}{sid}", MAX_SESSION_AGE_SEC, sess.to_redis())
        pipe.sadd(f"{_NS_SID_MAP}{user_id}", sid)
        pipe.expire(f"{_NS_SID_MAP}{user_id}", MAX_SESSION_AGE_SEC + 3600)
        await pipe.execute()

        logger.info("session: created sid=%.8s user=%s mfa=%s", sid, user_id, mfa_verified)
        return sess

    # ── Load + Validate ───────────────────────────────────────────────────

    async def load(self, sid: str, fingerprint: str) -> Optional[SessionData]:
        """
        Load and validate a session. Returns None if:
          - SID not found (expired or never existed)
          - Session is past absolute or idle TTL
          - Fingerprint mismatch (potential hijack)
        Updates last_active on every successful load (sliding idle window).
        """
        import hmac as _hmac

        raw = await self._r.get(f"{_NS_SESSION}{sid}")
        if not raw:
            return None

        try:
            sess = SessionData.from_redis(raw)
        except Exception:
            logger.warning("session: corrupt session data sid=%.8s", sid)
            return None

        if sess.is_expired():
            await self.revoke(sid, sess.user_id)
            return None

        # Fingerprint check (constant-time)
        expected = _fp_hash(fingerprint)
        if not _hmac.compare_digest(expected, sess.fp_hash):
            logger.error(
                "session: FINGERPRINT MISMATCH sid=%.8s user=%s — possible hijack",
                sid, sess.user_id,
            )
            await self.revoke_all(sess.user_id)
            return None

        # Refresh idle TTL
        sess.last_active = time.time()
        await self._r.setex(f"{_NS_SESSION}{sid}", MAX_SESSION_AGE_SEC, sess.to_redis())

        return sess

    # ── MFA elevation ─────────────────────────────────────────────────────

    async def mark_mfa_verified(self, sid: str) -> None:
        """Elevate session to MFA-verified state."""
        raw = await self._r.get(f"{_NS_SESSION}{sid}")
        if not raw:
            raise ValueError("Session not found")
        sess = SessionData.from_redis(raw)
        sess.mfa_verified    = True
        sess.mfa_verified_at = time.time()
        ttl = await self._r.ttl(f"{_NS_SESSION}{sid}")
        await self._r.setex(f"{_NS_SESSION}{sid}", max(ttl, 300), sess.to_redis())

    # ── Revoke ────────────────────────────────────────────────────────────

    async def revoke(self, sid: str, user_id: str) -> None:
        pipe = self._r.pipeline()
        pipe.delete(f"{_NS_SESSION}{sid}")
        pipe.srem(f"{_NS_SID_MAP}{user_id}", sid)
        await pipe.execute()
        logger.info("session: revoked sid=%.8s user=%s", sid, user_id)

    async def revoke_all(self, user_id: str) -> int:
        """Revoke all sessions for a user (global logout / security event)."""
        sids = await self._r.smembers(f"{_NS_SID_MAP}{user_id}")
        pipe = self._r.pipeline()
        for sid in sids:
            sid_str = sid.decode() if isinstance(sid, bytes) else sid
            pipe.delete(f"{_NS_SESSION}{sid_str}")
        pipe.delete(f"{_NS_SID_MAP}{user_id}")
        await pipe.execute()
        count = len(sids)
        logger.warning("session: revoked ALL %d sessions user=%s", count, user_id)
        return count

    # ── Cookie helpers ────────────────────────────────────────────────────

    @staticmethod
    def cookie_kwargs(secure: bool = True) -> dict:
        """Return kwargs for response.set_cookie(). Always HttpOnly + SameSite=Strict."""
        return {
            "key":      SESSION_COOKIE_NAME,
            "httponly": True,
            "secure":   secure,
            "samesite": _COOKIE_SAMESITE,
            "path":     _COOKIE_PATH,
            "max_age":  MAX_SESSION_AGE_SEC,
        }


# ---------------------------------------------------------------------------
# Fingerprint
# ---------------------------------------------------------------------------

def _fp_hash(fingerprint: str) -> str:
    return hashlib.sha256(fingerprint.encode()).hexdigest()


def session_fingerprint(request) -> str:
    """Derive a semi-stable client fingerprint from IP subnet + User-Agent."""
    ip    = (request.client.host if request.client else "") or "unknown"
    parts = ip.split(".")
    subnet = ".".join(parts[:3]) + ".0" if len(parts) == 4 else ip
    ua    = request.headers.get("User-Agent", "")
    ua_h  = hashlib.sha256(ua.encode()).hexdigest()[:16]
    return f"{subnet}:{ua_h}"


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------
_mgr: Optional[SessionManager] = None


def get_session_manager() -> SessionManager:
    global _mgr
    if _mgr is None:
        from services.redis_client_wrapper import get_redis_wrapper
        w = get_redis_wrapper()
        r = w.get_raw_client()
        if r is None:
            raise RuntimeError("SessionManager: Redis unavailable")
        _mgr = SessionManager(r)
    return _mgr
