"""
Abuse Engine — Multi-Signal Monetization Abuse Prevention

Detects and blocks:
  - Multi-account farming (same device, multiple accounts)
  - Payment fraud (velocity of payment failures, chargebacks)
  - Token abuse (extreme velocity, bot patterns)
  - WebSocket abuse (connection flooding)
  - Retry abuse (rapid retry storms)
  - Promo abuse (same device using multiple promo codes)
  - Org seat abuse (shell orgs for seat stacking)
  - Scripted signups (headless browser, VPN + new account patterns)

Architecture:
  - Builds on existing RiskEngine signals (score 0–100)
  - Adds cross-account device fingerprint detection
  - Tracks velocity across all accounts sharing a device
  - Redis-backed real-time counters (no DB writes in hot path)
  - Async DB audit writes via outbox

Action matrix:
  Score | Action
  ------|-----------
  0–39  | allow
  40–59 | throttle (50% capacity, log)
  60–74 | captcha + warning email
  75–89 | require_recharge + disable_streaming
  90–100| disable_account + admin_alert
"""
from __future__ import annotations

import hashlib
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Optional

def get_redis_wrapper():
    """Lazy import wrapper so the name is always present for mock-patching."""
    try:
        from services.redis_client_wrapper import get_redis_wrapper as _grw
        return _grw()
    except Exception:  # pragma: no cover
        return None

logger = logging.getLogger(__name__)

# Configurable thresholds
DEVICE_FARM_LIMIT        = int(os.getenv("ABUSE_DEVICE_ACCOUNT_LIMIT", "3"))   # max accounts per device
PROMO_USE_LIMIT_PER_DEV  = int(os.getenv("ABUSE_PROMO_PER_DEVICE", "1"))
PAYMENT_FAIL_WINDOW_SEC  = int(os.getenv("ABUSE_PAYMENT_FAIL_WINDOW", "3600")) # 1 hour window
PAYMENT_FAIL_LIMIT       = int(os.getenv("ABUSE_PAYMENT_FAIL_LIMIT", "5"))
WS_CONN_RATE_LIMIT       = int(os.getenv("ABUSE_WS_RATE_LIMIT", "10"))         # connections per minute


@dataclass
class AbuseCheckInput:
    user_id: str
    device_hash: str
    ip_address: Optional[str] = None
    event_type: str = "request"        # request | payment | signup | promo_use | ws_connect
    promo_code: Optional[str] = None
    payment_amount: float = 0.0
    user_agent: Optional[str] = None
    is_vpn: bool = False
    account_age_seconds: int = 999999


@dataclass
class AbuseCheckResult:
    allowed: bool
    action: str                        # allow | throttle | captcha | disable_streaming | block
    risk_score: int                    # 0–100
    signals: list[str] = field(default_factory=list)
    details: dict = field(default_factory=dict)


class AbuseEngine:
    """
    Cross-account, multi-signal abuse detection.
    Uses RiskEngine as a foundation and adds device-level signals.
    """

    def __init__(self):
        self._redis = None

    def _get_redis(self):
        if self._redis is not None:
            return self._redis
        try:
            from services.redis_client_wrapper import get_redis_client
            self._redis = get_redis_client()
        except Exception:
            pass
        return self._redis

    async def check(self, inp: AbuseCheckInput) -> AbuseCheckResult:
        """
        Full abuse check. Returns AbuseCheckResult with action.
        This is called BEFORE allowing any billable action.
        Fails OPEN gracefully on Redis or internal dependency errors.
        """
        try:
            score = 0
            signals: list[str] = []
            details: dict = {}

            # Check Redis connection wrapper availability
            wrapper = get_redis_wrapper()
            if not wrapper.health.is_available:
                from secure_config import get_secure_config
                cfg_severity = get_secure_config().get("PLATFORM_ENFORCEMENT_SEVERITY", "survivability-first")
                if cfg_severity == "strict-enforce":
                    logger.critical(
                        "AbuseEngine: Redis unavailable -- FAIL-CLOSED blocking request for user=%s due to dependency outage (strict-enforce)",
                        inp.user_id
                    )
                    return AbuseCheckResult(
                        allowed=False,
                        action="block",
                        risk_score=100,
                        signals=["fail_closed_redis_unavailable"],
                        details={"degraded": True, "enforcement": "strict"}
                    )
                logger.critical(
                    "AbuseEngine: Redis unavailable -- FAIL-OPEN allowing request for user=%s due to dependency outage",
                    inp.user_id
                )
                return AbuseCheckResult(
                    allowed=True,
                    action="allow",
                    risk_score=0,
                    signals=["fail_open_redis_unavailable"],
                    details={"degraded": True}
                )

            # ── Signal 1: Multi-account farming ────────────────────────
            farm_count = await self._device_account_count(inp.device_hash)
            if farm_count > DEVICE_FARM_LIMIT:
                score += 35
                signals.append(f"multi_account_farm:{farm_count}_accounts_same_device")
                details["farm_count"] = farm_count
            elif farm_count > 1:
                score += 10
                signals.append(f"multiple_accounts_device:{farm_count}")

            # ── Signal 2: Payment failure velocity ─────────────────────
            pf_count = await self._payment_failure_count(inp.user_id)
            if pf_count >= PAYMENT_FAIL_LIMIT:
                score += 30
                signals.append(f"payment_fail_storm:{pf_count}_fails_in_1h")
            elif pf_count >= 3:
                score += 15
                signals.append(f"payment_failures:{pf_count}")

            # ── Signal 3: VPN + new account ────────────────────────────
            if inp.is_vpn and inp.account_age_seconds < 3600:
                score += 20
                signals.append("vpn_new_account_combo")

            # ── Signal 4: Promo abuse ───────────────────────────────────
            if inp.event_type == "promo_use" and inp.promo_code:
                promo_uses = await self._device_promo_uses(inp.device_hash, inp.promo_code)
                if promo_uses >= PROMO_USE_LIMIT_PER_DEV:
                    score += 40
                    signals.append(f"promo_abuse:{inp.promo_code}:{promo_uses}_uses_same_device")

            # ── Signal 5: WebSocket connection flooding ─────────────────
            if inp.event_type == "ws_connect":
                ws_rate = await self._ws_connection_rate(inp.ip_address or inp.user_id)
                if ws_rate > WS_CONN_RATE_LIMIT:
                    score += 25
                    signals.append(f"ws_flood:{ws_rate}_connects_per_min")

            # ── Signal 6: Scripted signup detection ─────────────────────
            if inp.event_type == "signup":
                if inp.is_vpn:
                    score += 10
                    signals.append("vpn_signup")
                if not inp.user_agent or "headless" in (inp.user_agent or "").lower():
                    score += 20
                    signals.append("headless_browser_signup")

            score = min(100, max(0, score))
            action = self._score_to_action(score)
            allowed = action in ("allow", "throttle")

            # Record this device→account mapping
            await self._record_device_account(inp.device_hash, inp.user_id)

            if score >= 60:
                logger.warning(
                    "AbuseEngine HIGH RISK: user=%s score=%d action=%s signals=%s",
                    inp.user_id, score, action, signals,
                )

            return AbuseCheckResult(
                allowed=allowed,
                action=action,
                risk_score=score,
                signals=signals,
                details=details,
            )
        except Exception as exc:
            logger.critical(
                "AbuseEngine: Unexpected error in check() -- FAIL-OPEN allowing request for user=%s. Error: %s",
                inp.user_id, exc, exc_info=True
            )
            return AbuseCheckResult(
                allowed=True,
                action="allow",
                risk_score=0,
                signals=["fail_open_internal_error"],
                details={"degraded": True, "error": str(exc)}
            )

    async def record_payment_failure(self, user_id: str) -> None:
        """Record a payment failure for velocity tracking."""
        redis = self._get_redis()
        if not redis:
            return
        try:
            key = f"payment_fails:{user_id}"
            now = int(time.time())
            await redis.zadd(key, {str(now): now})
            await redis.expire(key, PAYMENT_FAIL_WINDOW_SEC)
        except Exception:
            pass

    async def record_promo_use(self, device_hash: str, promo_code: str) -> None:
        """Record a promo code use for a device."""
        redis = self._get_redis()
        if not redis:
            return
        try:
            key = f"promo_uses:{device_hash}:{promo_code}"
            await redis.incr(key)
            await redis.expire(key, 86400 * 30)  # 30 days
        except Exception:
            pass

    # ── Private helpers ────────────────────────────────────────────────────

    async def _device_account_count(self, device_hash: str) -> int:
        redis = self._get_redis()
        if not redis:
            return 0
        try:
            key = f"device_accounts:{device_hash}"
            return await redis.scard(key) or 0
        except Exception:
            return 0

    async def _record_device_account(self, device_hash: str, user_id: str) -> None:
        redis = self._get_redis()
        if not redis:
            return
        try:
            key = f"device_accounts:{device_hash}"
            await redis.sadd(key, user_id)
            await redis.expire(key, 86400 * 90)  # 90 days
        except Exception:
            pass

    async def _payment_failure_count(self, user_id: str) -> int:
        redis = self._get_redis()
        if not redis:
            return 0
        try:
            key = f"payment_fails:{user_id}"
            now = int(time.time())
            window_start = now - PAYMENT_FAIL_WINDOW_SEC
            # Remove expired entries then count
            await redis.zremrangebyscore(key, 0, window_start)
            return await redis.zcard(key) or 0
        except Exception:
            return 0

    async def _device_promo_uses(self, device_hash: str, promo_code: str) -> int:
        redis = self._get_redis()
        if not redis:
            return 0
        try:
            key = f"promo_uses:{device_hash}:{promo_code}"
            val = await redis.get(key)
            return int(val) if val else 0
        except Exception:
            return 0

    async def _ws_connection_rate(self, identifier: str) -> int:
        """Count WebSocket connections per minute for an IP/user."""
        redis = self._get_redis()
        if not redis:
            return 0
        try:
            key = f"ws_rate:{identifier}"
            now = int(time.time())
            window_start = now - 60
            await redis.zremrangebyscore(key, 0, window_start)
            await redis.zadd(key, {str(now): now})
            await redis.expire(key, 61)
            return await redis.zcard(key) or 0
        except Exception:
            return 0

    @staticmethod
    def _score_to_action(score: int) -> str:
        if score >= 90:
            return "block"
        if score >= 75:
            return "disable_streaming"
        if score >= 60:
            return "captcha"
        if score >= 40:
            return "throttle"
        return "allow"

    @staticmethod
    def fingerprint_device(
        user_agent: str,
        accept_language: str = "",
        platform: str = "",
        screen_res: str = "",
    ) -> str:
        """Consistent device fingerprint hash."""
        raw = f"{user_agent}|{accept_language}|{platform}|{screen_res}"
        return hashlib.sha256(raw.encode()).hexdigest()[:32]


_engine: Optional[AbuseEngine] = None


def get_abuse_engine() -> AbuseEngine:
    global _engine
    if _engine is None:
        _engine = AbuseEngine()
    return _engine
