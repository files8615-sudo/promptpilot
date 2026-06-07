"""
Closed Beta Program Service
- Invite-only onboarding (HMAC signed tokens)
- Cohort management
- Feature flag integration
- Usage throttling per beta org
- Rollout controls (pause/resume/rollback)
All operations idempotent, append-only audit trail.
"""
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone, timedelta
from enum import Enum
from typing import Dict, List, Optional

import redis.asyncio as aioredis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

log = logging.getLogger(__name__)

INVITE_SECRET = os.environ.get("BETA_INVITE_SECRET", secrets.token_hex(32))
INVITE_TTL_DAYS = int(os.environ.get("BETA_INVITE_TTL_DAYS", "7"))
DEFAULT_THROTTLE_RPM = int(os.environ.get("BETA_DEFAULT_THROTTLE_RPM", "60"))


class BetaCohort(str, Enum):
    WAVE_1 = "wave_1"    # Internal / design partners
    WAVE_2 = "wave_2"    # Early adopters
    WAVE_3 = "wave_3"    # General beta
    WAITLIST = "waitlist"


class BetaStatus(str, Enum):
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    GRADUATED = "graduated"
    REVOKED = "revoked"


@dataclass
class BetaOrg:
    org_id: str
    cohort: BetaCohort
    status: BetaStatus
    invite_token: str
    invited_by: str
    max_users: int = 10
    throttle_rpm: int = DEFAULT_THROTTLE_RPM
    feature_flags: Dict[str, bool] = field(default_factory=dict)
    onboarded_at: Optional[str] = None
    notes: str = ""


class BetaProgramService:
    def __init__(self, redis: aioredis.Redis, db: AsyncSession):
        self._redis = redis
        self._db = db

    # ── Invite management ─────────────────────────────────────────────────────

    def generate_invite_token(self, org_id: str, cohort: BetaCohort, invited_by: str) -> str:
        """HMAC-signed, time-bound invite token."""
        payload = f"{org_id}:{cohort.value}:{invited_by}:{int(time.time())}"
        sig = hmac.new(
            INVITE_SECRET.encode(), payload.encode(), hashlib.sha256
        ).hexdigest()
        raw = f"{payload}:{sig}"
        return raw.encode("utf-8").hex()

    def verify_invite_token(self, token: str) -> Optional[Dict]:
        """Returns decoded payload if valid and not expired."""
        try:
            raw = bytes.fromhex(token).decode("utf-8")
            *parts, sig = raw.split(":")
            payload = ":".join(parts)
            expected_sig = hmac.new(
                INVITE_SECRET.encode(), payload.encode(), hashlib.sha256
            ).hexdigest()
            if not hmac.compare_digest(sig, expected_sig):
                return None
            org_id, cohort, invited_by, ts = parts
            if int(time.time()) - int(ts) > INVITE_TTL_DAYS * 86400:
                return None
            return {"org_id": org_id, "cohort": cohort, "invited_by": invited_by}
        except Exception:
            return None

    async def create_invite(
        self,
        org_id: str,
        cohort: BetaCohort,
        invited_by: str,
        max_users: int = 10,
        throttle_rpm: int = DEFAULT_THROTTLE_RPM,
        feature_flags: Optional[Dict] = None,
    ) -> str:
        token = self.generate_invite_token(org_id, cohort, invited_by)
        await self._db.execute(
            text("""
                INSERT INTO beta_invites (
                    org_id, cohort, invited_by, token,
                    max_users, throttle_rpm, feature_flags,
                    status, created_at
                ) VALUES (
                    :org_id, :cohort, :invited_by, :token,
                    :max_users, :throttle_rpm, :feature_flags::jsonb,
                    'pending', NOW()
                ) ON CONFLICT (org_id) DO UPDATE SET
                    token = EXCLUDED.token,
                    cohort = EXCLUDED.cohort,
                    updated_at = NOW()
            """),
            {
                "org_id": org_id, "cohort": cohort.value, "invited_by": invited_by,
                "token": token, "max_users": max_users, "throttle_rpm": throttle_rpm,
                "feature_flags": json.dumps(feature_flags or {}),
            },
        )
        await self._db.commit()
        log.info("beta_invite_created org=%s cohort=%s", org_id, cohort.value)
        return token

    async def accept_invite(self, token: str, accepting_user_id: str) -> Optional[BetaOrg]:
        payload = self.verify_invite_token(token)
        if not payload:
            log.warning("beta_invite_invalid token=%s...", token[:16])
            return None

        org_id = payload["org_id"]
        result = await self._db.execute(
            text("SELECT * FROM beta_invites WHERE org_id=:org_id AND token=:token"),
            {"org_id": org_id, "token": token},
        )
        row = result.mappings().one_or_none()
        if not row:
            return None

        await self._db.execute(
            text("""
                UPDATE beta_invites
                SET status='active', onboarded_at=NOW(), accepting_user_id=:uid
                WHERE org_id=:org_id
            """),
            {"org_id": org_id, "uid": accepting_user_id},
        )
        await self._db.commit()

        # Cache active beta config in Redis for fast throttle checks
        await self._cache_beta_config(org_id, dict(row))
        await self._audit_event(org_id, "invite_accepted", {"user": accepting_user_id})
        return BetaOrg(
            org_id=org_id,
            cohort=BetaCohort(row["cohort"]),
            status=BetaStatus.ACTIVE,
            invite_token=token,
            invited_by=row["invited_by"],
            max_users=row["max_users"],
            throttle_rpm=row["throttle_rpm"],
            feature_flags=json.loads(row["feature_flags"] or "{}"),
        )

    # ── Throttling ────────────────────────────────────────────────────────────

    async def check_throttle(self, org_id: str) -> bool:
        """Returns True if request is allowed (not throttled)."""
        config = await self._get_beta_config(org_id)
        if not config:
            return True  # Non-beta orgs bypass
        rpm = int(config.get("throttle_rpm", DEFAULT_THROTTLE_RPM))
        key = f"beta:throttle:{org_id}:{int(time.time() // 60)}"
        count = await self._redis.incr(key)
        if count == 1:
            await self._redis.expire(key, 120)
        if count > rpm:
            log.warning("beta_throttle_exceeded org=%s count=%d rpm=%d", org_id, count, rpm)
            return False
        return True

    # ── Feature flags ─────────────────────────────────────────────────────────

    async def get_feature_flags(self, org_id: str) -> Dict[str, bool]:
        config = await self._get_beta_config(org_id)
        if not config:
            return {}
        return json.loads(config.get("feature_flags", "{}"))

    async def set_feature_flag(self, org_id: str, flag: str, enabled: bool) -> None:
        result = await self._db.execute(
            text("SELECT feature_flags FROM beta_invites WHERE org_id=:org_id"),
            {"org_id": org_id},
        )
        row = result.mappings().one_or_none()
        if not row:
            return
        flags = json.loads(row["feature_flags"] or "{}")
        flags[flag] = enabled
        await self._db.execute(
            text("UPDATE beta_invites SET feature_flags=:flags::jsonb WHERE org_id=:org_id"),
            {"flags": json.dumps(flags), "org_id": org_id},
        )
        await self._db.commit()
        config = await self._get_beta_config(org_id)
        if config:
            config["feature_flags"] = json.dumps(flags)
            await self._cache_beta_config(org_id, config)
        await self._audit_event(org_id, "feature_flag_set", {"flag": flag, "enabled": enabled})

    # ── Cohort management ─────────────────────────────────────────────────────

    async def list_cohort(self, cohort: BetaCohort) -> List[Dict]:
        result = await self._db.execute(
            text("SELECT * FROM beta_invites WHERE cohort=:cohort ORDER BY created_at"),
            {"cohort": cohort.value},
        )
        return [dict(r) for r in result.mappings()]

    async def suspend_org(self, org_id: str, reason: str) -> None:
        await self._db.execute(
            text("UPDATE beta_invites SET status='suspended' WHERE org_id=:org_id"),
            {"org_id": org_id},
        )
        await self._db.commit()
        await self._redis.delete(f"beta:config:{org_id}")
        await self._audit_event(org_id, "suspended", {"reason": reason})

    async def graduate_org(self, org_id: str) -> None:
        """Mark org as full production (graduate from beta)."""
        await self._db.execute(
            text("UPDATE beta_invites SET status='graduated' WHERE org_id=:org_id"),
            {"org_id": org_id},
        )
        await self._db.commit()
        await self._redis.delete(f"beta:config:{org_id}")
        await self._audit_event(org_id, "graduated", {})

    # ── Rollout controls ──────────────────────────────────────────────────────

    async def pause_rollout(self, cohort: BetaCohort, reason: str) -> None:
        key = f"beta:rollout:paused:{cohort.value}"
        await self._redis.setex(key, 86400, reason)
        log.warning("beta_rollout_paused cohort=%s reason=%s", cohort.value, reason)

    async def resume_rollout(self, cohort: BetaCohort) -> None:
        key = f"beta:rollout:paused:{cohort.value}"
        await self._redis.delete(key)
        log.info("beta_rollout_resumed cohort=%s", cohort.value)

    async def is_rollout_paused(self, cohort: BetaCohort) -> Optional[str]:
        key = f"beta:rollout:paused:{cohort.value}"
        reason = await self._redis.get(key)
        return reason.decode() if reason else None

    # ── Feedback ──────────────────────────────────────────────────────────────

    async def record_feedback(
        self,
        org_id: str,
        user_id: str,
        rating: int,
        category: str,
        message: str,
    ) -> None:
        await self._db.execute(
            text("""
                INSERT INTO beta_feedback (org_id, user_id, rating, category, message, created_at)
                VALUES (:org_id, :user_id, :rating, :category, :message, NOW())
            """),
            {"org_id": org_id, "user_id": user_id, "rating": rating,
             "category": category, "message": message[:2000]},
        )
        await self._db.commit()

    # ── Internal ──────────────────────────────────────────────────────────────

    async def _cache_beta_config(self, org_id: str, config: Dict) -> None:
        key = f"beta:config:{org_id}"
        await self._redis.setex(key, 3600, json.dumps({k: str(v) for k, v in config.items()}))

    async def _get_beta_config(self, org_id: str) -> Optional[Dict]:
        key = f"beta:config:{org_id}"
        raw = await self._redis.get(key)
        if raw:
            return json.loads(raw)
        # Fallback to DB
        result = await self._db.execute(
            text("SELECT * FROM beta_invites WHERE org_id=:org_id AND status='active'"),
            {"org_id": org_id},
        )
        row = result.mappings().one_or_none()
        if row:
            config = dict(row)
            await self._cache_beta_config(org_id, config)
            return config
        return None

    async def _audit_event(self, org_id: str, event: str, data: Dict) -> None:
        await self._db.execute(
            text("""
                INSERT INTO beta_audit_log (org_id, event, data, created_at)
                VALUES (:org_id, :event, :data::jsonb, NOW())
            """),
            {"org_id": org_id, "event": event, "data": json.dumps(data)},
        )
        await self._db.commit()
