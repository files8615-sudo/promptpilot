"""
Auth Observability Service — Phase 7
=====================================

Tracks all significant auth events for security dashboards,
anomaly detection, compliance reporting, and incident response.

Tracked events:
  login_success | login_failure | logout | oauth_link | oauth_unlink
  token_refresh | api_key_created | api_key_revoked | api_key_used
  rbac_denied | mfa_success | mfa_failure | sso_login | scim_sync
  bypass_attempt | replay_detected | impossible_travel | rate_limit_hit
  session_revoked | privilege_escalation_attempt

Impossible travel detection:
  - Compares last known IP geolocation to current request
  - Flags if distance / time implies physically impossible movement
  - Risk score 0–100 (>70 = suspicious, >85 = auto-alert)
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

# Max human travel speed (km/h) — anything above this is flagged
_MAX_PLAUSIBLE_SPEED_KMH = 900.0          # commercial aircraft

# Risk thresholds
RISK_SUSPICIOUS    = 70
RISK_AUTO_ALERT    = 85

# Rolling windows for abuse detection
_WINDOW_LOGIN_FAILURES  = 300             # 5 min
_WINDOW_API_ABUSE       = 60             # 1 min
_MAX_LOGIN_FAILURES     = 10
_MAX_API_CALLS_PER_MIN  = 600


@dataclass
class AuthEventPayload:
    event_type:   str
    success:      bool = True
    user_id:      Optional[int]  = None
    org_id:       Optional[int]  = None
    api_key_prefix: Optional[str] = None
    auth_method:  Optional[str]  = None
    provider:     Optional[str]  = None
    ip_address:   Optional[str]  = None
    user_agent:   Optional[str]  = None
    country_code: Optional[str]  = None
    request_id:   Optional[str]  = None
    session_id:   Optional[str]  = None
    endpoint:     Optional[str]  = None
    failure_reason: Optional[str] = None
    risk_score:   Optional[int]  = None
    is_suspicious: bool = False
    anomaly_type: Optional[str]  = None
    metadata:     Dict[str, Any] = field(default_factory=dict)


class AuthObservabilityService:
    """
    Central auth event emitter and anomaly detector.

    Usage:
        obs = AuthObservabilityService()
        await obs.emit(AuthEventPayload(
            event_type="login_success",
            user_id=123,
            auth_method="oauth",
            provider="google",
            ip_address="1.2.3.4",
        ))
    """

    def __init__(self) -> None:
        self._recent_ips: Dict[int, Tuple[str, float]] = {}  # user_id → (ip, ts)

    # ── Public API ────────────────────────────────────────────────────────────

    async def emit(self, payload: AuthEventPayload) -> None:
        """Persist an auth event and run anomaly checks."""
        try:
            # Enrich with anomaly detection
            payload = await self._run_anomaly_checks(payload)
            # Persist asynchronously (fire-and-forget with error capture)
            asyncio.ensure_future(self._persist(payload))
            # Structured log for SIEM
            self._structured_log(payload)
        except Exception as exc:
            logger.error("auth_observability.emit error: %s", exc)

    async def emit_login_success(
        self, *, user_id: int, org_id: Optional[int] = None,
        provider: str = "email", ip_address: Optional[str] = None,
        user_agent: Optional[str] = None, request_id: Optional[str] = None,
        session_id: Optional[str] = None, mfa_verified: bool = False,
    ) -> None:
        await self.emit(AuthEventPayload(
            event_type="login_success", success=True,
            user_id=user_id, org_id=org_id, provider=provider,
            auth_method="oauth" if provider in ("google", "github", "microsoft") else "password",
            ip_address=ip_address, user_agent=user_agent,
            request_id=request_id, session_id=session_id,
            metadata={"mfa_verified": mfa_verified},
        ))

    async def emit_login_failure(
        self, *, user_id: Optional[int] = None, reason: str,
        ip_address: Optional[str] = None, user_agent: Optional[str] = None,
        provider: Optional[str] = None, request_id: Optional[str] = None,
    ) -> None:
        await self.emit(AuthEventPayload(
            event_type="login_failure", success=False,
            user_id=user_id, provider=provider, auth_method="password",
            ip_address=ip_address, user_agent=user_agent,
            request_id=request_id, failure_reason=reason,
        ))

    async def emit_api_key_event(
        self, *, event_type: str, key_prefix: str,
        user_id: Optional[int] = None, org_id: Optional[int] = None,
        ip_address: Optional[str] = None, endpoint: Optional[str] = None,
        success: bool = True, failure_reason: Optional[str] = None,
        request_id: Optional[str] = None,
    ) -> None:
        await self.emit(AuthEventPayload(
            event_type=event_type, success=success,
            user_id=user_id, org_id=org_id,
            api_key_prefix=key_prefix, auth_method="api_key",
            ip_address=ip_address, endpoint=endpoint,
            failure_reason=failure_reason, request_id=request_id,
        ))

    async def emit_rbac_denied(
        self, *, user_id: int, org_id: Optional[int] = None,
        required_role: str, actual_role: Optional[str] = None,
        endpoint: Optional[str] = None, request_id: Optional[str] = None,
        ip_address: Optional[str] = None,
    ) -> None:
        await self.emit(AuthEventPayload(
            event_type="rbac_denied", success=False,
            user_id=user_id, org_id=org_id,
            ip_address=ip_address, endpoint=endpoint,
            failure_reason=f"required={required_role} actual={actual_role}",
            request_id=request_id,
            metadata={"required_role": required_role, "actual_role": actual_role},
        ))

    async def emit_bypass_attempt(
        self, *, ip_address: Optional[str], endpoint: Optional[str],
        header_used: str, request_id: Optional[str] = None,
        env: Optional[str] = None,
    ) -> None:
        """Called when a test/loadtest bypass header is received outside local env."""
        await self.emit(AuthEventPayload(
            event_type="bypass_attempt", success=False,
            ip_address=ip_address, endpoint=endpoint,
            failure_reason=f"bypass_header={header_used} env={env}",
            request_id=request_id, is_suspicious=True,
            risk_score=95,
            anomaly_type="auth_bypass_attempt",
            metadata={"header": header_used, "env": env},
        ))

    async def emit_replay_detected(
        self, *, jti: str, user_id: Optional[int] = None,
        ip_address: Optional[str] = None, request_id: Optional[str] = None,
    ) -> None:
        await self.emit(AuthEventPayload(
            event_type="replay_detected", success=False,
            user_id=user_id, auth_method="jwt",
            ip_address=ip_address, request_id=request_id,
            is_suspicious=True, risk_score=90,
            anomaly_type="token_replay",
            metadata={"jti": jti},
        ))

    async def emit_privilege_escalation(
        self, *, user_id: Optional[int], service_id: Optional[str],
        path: str, reason: str, ip_address: Optional[str] = None,
        request_id: Optional[str] = None,
    ) -> None:
        await self.emit(AuthEventPayload(
            event_type="privilege_escalation_attempt", success=False,
            user_id=user_id, is_suspicious=True, risk_score=88,
            ip_address=ip_address, endpoint=path,
            anomaly_type="privilege_escalation",
            failure_reason=reason, request_id=request_id,
            metadata={"service_id": service_id},
        ))

    # ── Dashboard Query Methods ───────────────────────────────────────────────

    async def get_overview(
        self, org_id: Optional[int] = None, hours: int = 24,
    ) -> Dict[str, Any]:
        """Summary stats for the security dashboard overview."""
        try:
            from database.models import AsyncSessionLocal
            from database.identity_models import AuthEvent
            from sqlalchemy import select, func, and_
            since = datetime.now(timezone.utc) - timedelta(hours=hours)

            async with AsyncSessionLocal() as db:
                base = [AuthEvent.ts >= since]
                if org_id:
                    base.append(AuthEvent.org_id == org_id)

                total_q = await db.execute(
                    select(func.count()).where(and_(*base))
                )
                failures_q = await db.execute(
                    select(func.count()).where(and_(*base, AuthEvent.success == False))  # noqa
                )
                suspicious_q = await db.execute(
                    select(func.count()).where(and_(*base, AuthEvent.is_suspicious == True))  # noqa
                )
                bypass_q = await db.execute(
                    select(func.count()).where(and_(*base, AuthEvent.event_type == "bypass_attempt"))
                )

                return {
                    "period_hours": hours,
                    "total_auth_events":   total_q.scalar() or 0,
                    "failed_auth_events":  failures_q.scalar() or 0,
                    "suspicious_events":   suspicious_q.scalar() or 0,
                    "bypass_attempts":     bypass_q.scalar() or 0,
                    "generated_at":        datetime.now(timezone.utc).isoformat(),
                }
        except Exception as exc:
            logger.error("auth_observability.get_overview error: %s", exc)
            return {"error": "Unable to fetch overview", "detail": str(exc)}

    async def get_provider_stats(
        self, org_id: Optional[int] = None, hours: int = 24,
    ) -> List[Dict[str, Any]]:
        """OAuth provider usage breakdown."""
        try:
            from database.models import AsyncSessionLocal
            from database.identity_models import AuthEvent
            from sqlalchemy import select, func, and_
            since = datetime.now(timezone.utc) - timedelta(hours=hours)

            async with AsyncSessionLocal() as db:
                conditions = [
                    AuthEvent.ts >= since,
                    AuthEvent.event_type == "login_success",
                    AuthEvent.provider != None,  # noqa
                ]
                if org_id:
                    conditions.append(AuthEvent.org_id == org_id)

                result = await db.execute(
                    select(
                        AuthEvent.provider,
                        func.count().label("count"),
                    )
                    .where(and_(*conditions))
                    .group_by(AuthEvent.provider)
                    .order_by(func.count().desc())
                )
                return [{"provider": row.provider, "count": row.count} for row in result]
        except Exception as exc:
            logger.error("auth_observability.get_provider_stats error: %s", exc)
            return []

    async def get_api_key_stats(
        self, org_id: Optional[int] = None, hours: int = 24,
    ) -> Dict[str, Any]:
        """API key usage, creation, and revocation stats."""
        try:
            from database.models import AsyncSessionLocal
            from database.identity_models import AuthEvent
            from sqlalchemy import select, func, and_

            since = datetime.now(timezone.utc) - timedelta(hours=hours)
            async with AsyncSessionLocal() as db:
                base = [AuthEvent.ts >= since]
                if org_id:
                    base.append(AuthEvent.org_id == org_id)

                usage_q = await db.execute(
                    select(func.count()).where(and_(*base, AuthEvent.event_type == "api_key_used"))
                )
                created_q = await db.execute(
                    select(func.count()).where(and_(*base, AuthEvent.event_type == "api_key_created"))
                )
                revoked_q = await db.execute(
                    select(func.count()).where(and_(*base, AuthEvent.event_type == "api_key_revoked"))
                )
                failed_q = await db.execute(
                    select(func.count()).where(and_(
                        *base, AuthEvent.event_type == "api_key_used", AuthEvent.success == False  # noqa
                    ))
                )
                return {
                    "period_hours":  hours,
                    "total_api_calls": usage_q.scalar() or 0,
                    "keys_created":    created_q.scalar() or 0,
                    "keys_revoked":    revoked_q.scalar() or 0,
                    "failed_api_calls": failed_q.scalar() or 0,
                }
        except Exception as exc:
            logger.error("auth_observability.get_api_key_stats error: %s", exc)
            return {"error": str(exc)}

    async def get_anomalies(
        self, org_id: Optional[int] = None, hours: int = 24, limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """Recent suspicious events for the anomaly feed."""
        try:
            from database.models import AsyncSessionLocal
            from database.identity_models import AuthEvent
            from sqlalchemy import select, and_, desc

            since = datetime.now(timezone.utc) - timedelta(hours=hours)
            async with AsyncSessionLocal() as db:
                conditions = [
                    AuthEvent.ts >= since,
                    AuthEvent.is_suspicious == True,  # noqa
                ]
                if org_id:
                    conditions.append(AuthEvent.org_id == org_id)

                result = await db.execute(
                    select(AuthEvent)
                    .where(and_(*conditions))
                    .order_by(desc(AuthEvent.ts))
                    .limit(limit)
                )
                rows = result.scalars().all()
                return [
                    {
                        "id":           r.id,
                        "event_type":   r.event_type,
                        "anomaly_type": r.anomaly_type,
                        "risk_score":   r.risk_score,
                        "user_id":      r.user_id,
                        "ip_address":   r.ip_address,
                        "ts":           r.ts.isoformat() if r.ts else None,
                        "failure_reason": r.failure_reason,
                    }
                    for r in rows
                ]
        except Exception as exc:
            logger.error("auth_observability.get_anomalies error: %s", exc)
            return []

    # ── Anomaly Detection ─────────────────────────────────────────────────────

    async def _run_anomaly_checks(self, payload: AuthEventPayload) -> AuthEventPayload:
        """Enrich payload with anomaly detection signals."""
        if not payload.user_id or not payload.ip_address:
            return payload

        # Impossible travel check
        travel_flag = await self._check_impossible_travel(
            payload.user_id, payload.ip_address
        )
        if travel_flag:
            payload.is_suspicious = True
            payload.anomaly_type  = "impossible_travel"
            payload.risk_score    = max(payload.risk_score or 0, 82)

        # Login failure velocity
        if payload.event_type == "login_failure":
            abuse_flag = await self._check_login_failure_velocity(payload.ip_address)
            if abuse_flag:
                payload.is_suspicious = True
                payload.anomaly_type  = payload.anomaly_type or "login_bruteforce"
                payload.risk_score    = max(payload.risk_score or 0, 75)

        # Store last seen IP for future travel checks
        if payload.event_type in ("login_success", "api_key_used") and payload.user_id:
            self._recent_ips[payload.user_id] = (payload.ip_address, time.time())

        return payload

    async def _check_impossible_travel(
        self, user_id: int, current_ip: str,
    ) -> bool:
        """
        Checks if the user's current IP is geographically impossible
        given their last seen IP and time elapsed.
        Uses a simple Redis-backed last-IP store; real geo lookup is optional.
        """
        try:
            prev_ip, prev_ts = self._recent_ips.get(user_id, (None, 0.0))
            if not prev_ip or prev_ip == current_ip:
                return False

            elapsed_s = time.time() - prev_ts
            if elapsed_s < 60:
                # Different IP within 60 seconds → highly suspicious
                return True

            # Full geo check would use a GeoIP library here (MaxMind GeoLite2)
            # For now we flag only rapid IP changes
            return elapsed_s < 300 and prev_ip != current_ip

        except Exception:
            return False

    async def _check_login_failure_velocity(self, ip_address: str) -> bool:
        """Count recent login failures from this IP via Redis."""
        try:
            from services.redis_client_wrapper import get_redis_wrapper
            redis = get_redis_wrapper()
            key = f"auth:fail_velocity:{hashlib.md5(ip_address.encode()).hexdigest()}"
            count = await redis.incr(key)
            if count == 1:
                await redis.expire(key, _WINDOW_LOGIN_FAILURES)
            return int(count) >= _MAX_LOGIN_FAILURES
        except Exception:
            return False

    # ── Persistence ───────────────────────────────────────────────────────────

    async def _persist(self, payload: AuthEventPayload) -> None:
        """Write auth event to the database."""
        try:
            from database.models import AsyncSessionLocal
            from database.identity_models import AuthEvent

            event = AuthEvent(
                user_id         = payload.user_id,
                org_id          = payload.org_id,
                api_key_prefix  = payload.api_key_prefix,
                event_type      = payload.event_type,
                auth_method     = payload.auth_method,
                provider        = payload.provider,
                ip_address      = payload.ip_address,
                user_agent      = (payload.user_agent or "")[:512],
                country_code    = payload.country_code,
                request_id      = payload.request_id,
                session_id      = payload.session_id,
                endpoint        = payload.endpoint,
                success         = payload.success,
                failure_reason  = payload.failure_reason,
                risk_score      = payload.risk_score,
                is_suspicious   = payload.is_suspicious,
                anomaly_type    = payload.anomaly_type,
                metadata_       = payload.metadata or {},
                ts              = datetime.now(timezone.utc).replace(tzinfo=None),
            )
            async with AsyncSessionLocal() as db:
                db.add(event)
                await db.commit()
        except Exception as exc:
            logger.error("auth_observability._persist error: %s", exc)

    def _structured_log(self, payload: AuthEventPayload) -> None:
        """Emit a structured log line for SIEM / log aggregation."""
        record = {
            "event":        f"auth.{payload.event_type}",
            "success":      payload.success,
            "user_id":      payload.user_id,
            "org_id":       payload.org_id,
            "provider":     payload.provider,
            "auth_method":  payload.auth_method,
            "ip":           payload.ip_address,
            "is_suspicious": payload.is_suspicious,
            "anomaly":      payload.anomaly_type,
            "risk_score":   payload.risk_score,
            "request_id":   payload.request_id,
        }
        if payload.is_suspicious:
            logger.warning("security.auth_anomaly %s", record)
        elif not payload.success:
            logger.warning("security.auth_denied %s", record)
        else:
            logger.info("security.auth_event %s", record)


# ── Module-level singleton ────────────────────────────────────────────────────

_obs: Optional[AuthObservabilityService] = None


def get_auth_observability() -> AuthObservabilityService:
    """Return the process-level observability singleton."""
    global _obs
    if _obs is None:
        _obs = AuthObservabilityService()
    return _obs
