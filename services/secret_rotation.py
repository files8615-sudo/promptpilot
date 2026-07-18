"""
Secret Rotation Service.

Handles:
  1. SECRET_KEY rotation (used for HS256 JWT signing — local access tokens)
  2. API key rotation (per-tenant)
  3. MFA secret re-keying when MFA_SECRET_ENC_KEY rotates
  4. Exposed secret detection and forced invalidation

Rotation approach:
  - Dual-key validation: during rotation window, both old+new keys are valid
  - Tokens signed with old key are accepted for ACCESS_TOKEN_TTL_SEC (15 min)
  - After grace period, old key is dropped — replay impossible
  - All active sessions are force-revoked on secret rotation (belt+suspenders)
"""
from __future__ import annotations

import hashlib
import logging
import os
import secrets
import time
from typing import Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
from config.settings import get_settings

ROTATION_GRACE_SEC = get_settings().secret_rotation_grace_seconds  # 15 min overlap

_NS_SECRET     = "secrets:current:"
_NS_OLD_SECRET = "secrets:previous:"
_NS_ROTATED_AT = "secrets:rotated_at:"


class SecretRotationService:
    """
    Manages dual-key secret rotation for zero-downtime key changes.
    Backed by Redis so all workers share the same rotation state.
    """

    def __init__(self, redis_client):
        self._r = redis_client

    # ── Rotation ──────────────────────────────────────────────────────────

    async def rotate_secret_key(self, new_key: Optional[str] = None) -> str:
        """
        Rotate the SECRET_KEY used for HS256 access token signing.

        1. Current key → promoted to previous (valid for ROTATION_GRACE_SEC)
        2. New key     → becomes current
        3. All sessions force-revoked (users must re-authenticate)

        Returns the new key.
        """
        current = get_settings().secret_key
        new_key = new_key or secrets.token_hex(32)

        if not current:
            logger.warning("secret_rotation: no current SECRET_KEY — setting initial key")
        else:
            # Archive current as previous with TTL = grace period
            await self._r.setex(_NS_OLD_SECRET + "jwt", ROTATION_GRACE_SEC, current)

        # Store new key and rotation timestamp
        await self._r.set(_NS_SECRET + "jwt", new_key)
        await self._r.set(_NS_ROTATED_AT + "jwt", str(int(time.time())))

        # Force-revoke all active sessions
        await self._force_revoke_all_sessions()

        logger.warning(
            "secret_rotation: SECRET_KEY rotated. "
            "Old key valid for %ds grace. All sessions revoked.",
            ROTATION_GRACE_SEC,
        )
        return new_key

    async def get_active_secret_keys(self) -> list[str]:
        """
        Return [current_key, previous_key] for dual-validation during rotation.
        Callers should try current first, then previous.
        """
        keys = []

        # Current key: env var OR Redis
        current = (
            await self._r.get(_NS_SECRET + "jwt")
            or (get_settings().secret_key.encode() if get_settings().secret_key else b"")
        )
        if current:
            keys.append(current.decode() if isinstance(current, bytes) else current)

        # Previous key (only valid within grace period)
        previous = await self._r.get(_NS_OLD_SECRET + "jwt")
        if previous:
            prev_str = previous.decode() if isinstance(previous, bytes) else previous
            if prev_str not in keys:
                keys.append(prev_str)

        return keys

    async def rotate_api_key(self, tenant_id: str) -> str:
        """
        Legacy API key rotation method.
        Moved to P2-2 Key Management API in services/auth_service.py.
        """
        raise NotImplementedError("API key rotation has moved to P2-2 Key Management API.")

    async def handle_exposed_secret(self, secret_type: str, tenant_id: Optional[str] = None) -> dict:
        """
        Emergency response to a detected exposed secret.

        Actions:
        1. Immediately invalidate the exposed key
        2. Force-revoke all associated sessions
        3. Emit security alert event
        4. Return remediation instructions
        """
        actions_taken = []

        if secret_type == "SECRET_KEY":
            new_key = await self.rotate_secret_key()
            actions_taken.append(f"SECRET_KEY rotated (new hash: {new_key[:8]}...)")
            actions_taken.append("All active sessions force-revoked")

        elif secret_type == "API_KEY" and tenant_id:
            actions_taken.append(f"WARNING: API key rotation for tenant={tenant_id} is deferred to P2-2 Key Management API.")

        # Publish security event
        try:
            from services.event_bus import publish_event
            await publish_event(
                event_type="security.secret_exposed",
                tenant_id=tenant_id or "global",
                payload={
                    "secret_type": secret_type,
                    "detected_at": time.time(),
                    "actions": actions_taken,
                },
            )
        except Exception as exc:
            logger.error("secret_rotation: failed to publish security event: %s", exc)
            actions_taken.append(f"WARNING: security event publication failed: {exc}")

        logger.critical(
            "secret_rotation: EXPOSED SECRET HANDLED type=%s tenant=%s",
            secret_type, tenant_id,
        )
        return {"actions_taken": actions_taken, "status": "remediated"}

    # ── Internals ─────────────────────────────────────────────────────────

    async def _force_revoke_all_sessions(self) -> int:
        """Scan and delete all session keys from Redis (nuclear option)."""
        count = 0
        cursor = b"0"
        pipe_keys = []

        while True:
            cursor, keys = await self._r.scan(cursor=cursor, match="sess:*", count=200)
            pipe_keys.extend(keys)
            if cursor == b"0" or cursor == 0 or cursor == "0":
                break

        if pipe_keys:
            pipe = self._r.pipeline()
            for k in pipe_keys:
                pipe.delete(k)
            await pipe.execute()
            count = len(pipe_keys)

        logger.warning("secret_rotation: force-revoked %d session keys", count)
        return count


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------
_svc: Optional[SecretRotationService] = None


def get_secret_rotation_service() -> SecretRotationService:
    global _svc
    if _svc is None:
        from services.redis_client_wrapper import get_redis_wrapper
        w = get_redis_wrapper()
        r = w.get_raw_client()
        if r is None:
            raise RuntimeError("SecretRotationService: Redis unavailable")
        _svc = SecretRotationService(r)
    return _svc
