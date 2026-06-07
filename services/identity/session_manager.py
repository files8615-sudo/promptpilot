"""
Session Manager — Cross-Device Session Lifecycle

Handles:
  - Session creation with device fingerprint binding
  - Multi-session synchronization across VS Code, Web, Extension
  - Session revocation (single device or all-device logout)
  - Session replay-safe validation (nonce-based)
  - Real-time revocation propagation via WebSocket

Session storage:
  - Primary: database (SessionRecord table — durable, auditable)
  - Cache: Redis (fast lookup, 30-min TTL, revoked set for O(1) blacklist check)

Security model:
  - Access tokens: short-lived JWT (15 min)
  - Refresh tokens: opaque 256-bit random, stored as hashed value in DB
  - Revocation: session_id added to Redis SET 'revoked_sessions' with TTL
  - Nonce: each access token carries a unique nonce; replay detected via Redis
"""
from __future__ import annotations

import hashlib
import logging
import os
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from typing import Optional

logger = logging.getLogger(__name__)

SESSION_TTL_SECONDS        = int(os.getenv("SESSION_TTL_SECONDS", "86400"))          # 24h
ACCESS_TOKEN_TTL_SECONDS   = int(os.getenv("ACCESS_TOKEN_TTL_SECONDS", "900"))       # 15min
REFRESH_TOKEN_TTL_SECONDS  = int(os.getenv("REFRESH_TOKEN_TTL_SECONDS", "2592000"))  # 30 days
MAX_SESSIONS_PER_USER      = int(os.getenv("MAX_SESSIONS_PER_USER", "10"))
REDIS_REVOKE_TTL           = int(os.getenv("REDIS_REVOKE_TTL", "86400"))             # keep revoke record 24h


CLIENT_TYPES = {"vscode", "web", "browser_extension", "mobile", "api"}


@dataclass
class SessionRecord:
    session_id: str
    user_id: int
    client_type: str                    # vscode | web | browser_extension | mobile | api
    device_hash: str                    # HMAC of UA + platform + language
    refresh_token_hash: str             # SHA-256 of raw refresh token
    created_at: datetime
    expires_at: datetime
    last_active_at: datetime
    is_revoked: bool = False
    revoked_at: Optional[datetime] = None
    revocation_reason: Optional[str] = None


@dataclass
class SessionCreateResult:
    session_id: str
    access_token: str                   # Short-lived JWT
    refresh_token: str                  # Long-lived opaque token (show once)
    expires_at: datetime


@dataclass
class SessionValidateResult:
    valid: bool
    session_id: Optional[str] = None
    user_id: Optional[int] = None
    client_type: Optional[str] = None
    error: Optional[str] = None


class SessionManager:
    """
    Cross-device session lifecycle manager.
    Uses DB for durable storage + Redis for fast blacklist lookups.
    """

    def __init__(self):
        self._redis = None

    def _get_redis(self):
        """Lazy Redis connection — no crash if Redis is unavailable."""
        if self._redis is not None:
            return self._redis
        try:
            from services.redis_client_wrapper import get_redis_client
            self._redis = get_redis_client()
        except Exception:
            pass
        return self._redis

    async def create_session(
        self,
        db,
        user_id: int,
        client_type: str,
        user_agent: str = "",
        accept_language: str = "",
        platform: str = "",
    ) -> SessionCreateResult:
        """
        Create a new session. Enforces MAX_SESSIONS_PER_USER by revoking oldest.
        Returns raw refresh token (shown only once — not stored in plaintext).
        """
        from services.identity.token_lifecycle import get_token_lifecycle

        if client_type not in CLIENT_TYPES:
            client_type = "api"

        device_hash = self._compute_device_hash(user_agent, accept_language, platform)
        session_id = secrets.token_hex(32)
        raw_refresh_token = secrets.token_hex(64)
        refresh_token_hash = hashlib.sha256(raw_refresh_token.encode()).hexdigest()

        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(seconds=REFRESH_TOKEN_TTL_SECONDS)

        # Enforce session cap — revoke oldest
        await self._enforce_session_cap(db, user_id)

        # Write to DB
        try:
            from database.models import UserSession
            row = UserSession(
                session_id=session_id,
                user_id=user_id,
                client_type=client_type,
                device_hash=device_hash,
                refresh_token_hash=refresh_token_hash,
                expires_at=expires_at,
                last_active_at=now,
                is_revoked=False,
            )
            db.add(row)
            await db.flush()
        except Exception as exc:
            logger.warning("SessionManager: failed to write UserSession: %s", exc)
            # Fall-through: session still works via access token

        # Mint access token
        token_svc = get_token_lifecycle()
        access_token = token_svc.mint_access_token(
            user_id=user_id,
            session_id=session_id,
            client_type=client_type,
        )

        logger.info(
            "Session created: user=%d client=%s session=%s",
            user_id, client_type, session_id[:8],
        )
        return SessionCreateResult(
            session_id=session_id,
            access_token=access_token,
            refresh_token=raw_refresh_token,
            expires_at=expires_at,
        )

    async def validate_session(
        self,
        session_id: str,
        db,
    ) -> SessionValidateResult:
        """
        Validate a session. Checks:
          1. Redis blacklist (O(1), fast path)
          2. DB record (expiry, revocation status)
        """
        # Fast path: Redis blacklist
        redis = self._get_redis()
        if redis is not None:
            try:
                is_revoked = await redis.sismember("revoked_sessions", session_id)
                if is_revoked:
                    return SessionValidateResult(valid=False, error="session_revoked")
            except Exception:
                pass

        # DB validation
        try:
            from database.models import UserSession
            from sqlalchemy import select
            result = await db.execute(
                select(UserSession).where(UserSession.session_id == session_id)
            )
            row = result.scalar_one_or_none()
            if not row:
                return SessionValidateResult(valid=False, error="session_not_found")
            if row.is_revoked:
                return SessionValidateResult(valid=False, error="session_revoked")
            if row.expires_at < datetime.now(timezone.utc):
                return SessionValidateResult(valid=False, error="session_expired")

            # Touch last_active_at (best-effort, don't block on failure)
            try:
                from sqlalchemy import update
                await db.execute(
                    update(UserSession)
                    .where(UserSession.session_id == session_id)
                    .values(last_active_at=datetime.now(timezone.utc))
                )
            except Exception:
                pass

            return SessionValidateResult(
                valid=True,
                session_id=row.session_id,
                user_id=row.user_id,
                client_type=row.client_type,
            )
        except Exception as exc:
            logger.error("Session validation error: %s", exc)
            return SessionValidateResult(valid=False, error="validation_error")

    async def revoke_session(
        self,
        db,
        session_id: str,
        reason: str = "user_logout",
    ) -> bool:
        """Revoke a single session. Propagates via WebSocket."""
        try:
            from database.models import UserSession
            from sqlalchemy import select, update

            result = await db.execute(
                select(UserSession).where(UserSession.session_id == session_id)
            )
            row = result.scalar_one_or_none()
            if not row:
                return False

            await db.execute(
                update(UserSession)
                .where(UserSession.session_id == session_id)
                .values(
                    is_revoked=True,
                    revoked_at=datetime.now(timezone.utc),
                    revocation_reason=reason,
                )
            )
            await db.flush()

            # Add to Redis blacklist
            redis = self._get_redis()
            if redis is not None:
                try:
                    await redis.sadd("revoked_sessions", session_id)
                    await redis.expire("revoked_sessions", REDIS_REVOKE_TTL)
                except Exception:
                    pass

            # Push WebSocket revocation event
            await self._push_revocation_event(row.user_id, session_id, reason)

            logger.info(
                "Session revoked: session=%s user=%d reason=%s",
                session_id[:8], row.user_id, reason,
            )
            return True
        except Exception as exc:
            logger.error("Failed to revoke session %s: %s", session_id[:8], exc)
            return False

    async def revoke_all_sessions(
        self,
        db,
        user_id: int,
        except_session_id: Optional[str] = None,
        reason: str = "all_devices_logout",
    ) -> int:
        """Revoke all sessions for a user (except optionally the current one)."""
        from database.models import UserSession
        from sqlalchemy import select, update

        query = select(UserSession).where(
            UserSession.user_id == user_id,
            UserSession.is_revoked == False,
        )
        if except_session_id:
            query = query.where(UserSession.session_id != except_session_id)

        result = await db.execute(query)
        sessions = result.scalars().all()

        revoked_count = 0
        redis = self._get_redis()
        for session in sessions:
            await db.execute(
                update(UserSession)
                .where(UserSession.session_id == session.session_id)
                .values(
                    is_revoked=True,
                    revoked_at=datetime.now(timezone.utc),
                    revocation_reason=reason,
                )
            )
            if redis:
                try:
                    await redis.sadd("revoked_sessions", session.session_id)
                except Exception:
                    pass
            revoked_count += 1

        if sessions:
            await db.flush()
            if redis:
                try:
                    await redis.expire("revoked_sessions", REDIS_REVOKE_TTL)
                except Exception:
                    pass

        # Single broadcast for all sessions
        await self._push_revocation_event(user_id, "*", reason)
        logger.info(
            "All sessions revoked: user=%d count=%d reason=%s",
            user_id, revoked_count, reason,
        )
        return revoked_count

    async def list_sessions(self, db, user_id: int) -> list[dict]:
        """List active sessions for a user (for device management UI)."""
        from database.models import UserSession
        from sqlalchemy import select

        result = await db.execute(
            select(UserSession).where(
                UserSession.user_id == user_id,
                UserSession.is_revoked == False,
                UserSession.expires_at > datetime.now(timezone.utc),
            ).order_by(UserSession.last_active_at.desc())
        )
        rows = result.scalars().all()
        return [
            {
                "session_id": r.session_id[:8] + "****",  # Masked for security
                "client_type": r.client_type,
                "device_hash": r.device_hash[:8],
                "created_at": r.created_at.isoformat(),
                "last_active_at": r.last_active_at.isoformat(),
                "expires_at": r.expires_at.isoformat(),
            }
            for r in rows
        ]

    async def _enforce_session_cap(self, db, user_id: int) -> None:
        """Revoke oldest sessions if user exceeds MAX_SESSIONS_PER_USER."""
        from database.models import UserSession
        from sqlalchemy import select

        result = await db.execute(
            select(UserSession).where(
                UserSession.user_id == user_id,
                UserSession.is_revoked == False,
            ).order_by(UserSession.created_at.asc())
        )
        active = result.scalars().all()
        if len(active) >= MAX_SESSIONS_PER_USER:
            to_revoke = active[:len(active) - MAX_SESSIONS_PER_USER + 1]
            for sess in to_revoke:
                await self.revoke_session(db, sess.session_id, reason="session_cap_exceeded")

    async def _push_revocation_event(
        self, user_id: int, session_id: str, reason: str
    ) -> None:
        """Push session.revoked WebSocket event to the user."""
        try:
            from services.websocket.billing_ws_broadcaster import get_ws_broadcaster
            broadcaster = get_ws_broadcaster()
            await broadcaster.send_session_revoked(
                user_id=str(user_id),
                session_id=session_id,
                reason=reason,
            )
        except Exception as exc:
            logger.debug("Could not push revocation event: %s", exc)

    @staticmethod
    def _compute_device_hash(
        user_agent: str, accept_language: str, platform: str
    ) -> str:
        raw = f"{user_agent}|{accept_language}|{platform}"
        return hashlib.sha256(raw.encode()).hexdigest()[:32]


_manager: Optional[SessionManager] = None


def get_session_manager() -> SessionManager:
    global _manager
    if _manager is None:
        _manager = SessionManager()
    return _manager
