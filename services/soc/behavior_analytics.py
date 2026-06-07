"""
Behavior Analytics -- Phase 2 SOC

Tracks per-tenant request rate over time and detects behavioral anomalies
via z-score analysis.

Redis schema:
    soc:behavior:{tenant_id}:hour:{YYYY-MM-DD-HH}   INTEGER   TTL=8d
"""
from __future__ import annotations

import asyncio
import logging
import math
import os
from datetime import datetime, timezone, timedelta
from typing import Optional

logger = logging.getLogger(__name__)

_HOUR_TTL = 8 * 86_400   # 8 days


def _hour_key_for(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d-%H")


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _get_redis():
    try:
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        return wrapper.get_raw_client() if wrapper.health.is_available else None
    except Exception:
        return None


class BehaviorAnalytics:
    """Per-tenant request rate tracking with z-score anomaly detection."""

    async def record_request(self, tenant_id: str, route: str) -> None:
        """Increment the current hour's request counter for the tenant."""
        r = _get_redis()
        if not r:
            return
        key = f"soc:behavior:{tenant_id}:hour:{_hour_key_for(_now_utc())}"
        try:
            pipe = r.pipeline()
            pipe.incr(key)
            pipe.expire(key, _HOUR_TTL)
            await asyncio.wait_for(pipe.execute(), timeout=0.3)
        except Exception as exc:
            logger.debug("record_request failed: %s", exc)

    async def compute_anomaly_score(self, tenant_id: str) -> float:
        """
        Compute z-score of the current hour vs the last 168-hour history.

        Returns:
            float -- z-score (positive = above average).
                     Returns 0.0 when insufficient data or Redis unavailable.
        """
        r = _get_redis()
        if not r:
            return 0.0

        now = _now_utc()
        # Build keys for the last 168 hours (7 days) excluding current hour
        history_keys = [
            f"soc:behavior:{tenant_id}:hour:{_hour_key_for(now - timedelta(hours=i))}"
            for i in range(1, 169)
        ]
        current_key = f"soc:behavior:{tenant_id}:hour:{_hour_key_for(now)}"

        try:
            pipe = r.pipeline()
            for k in history_keys:
                pipe.get(k)
            pipe.get(current_key)
            results = await asyncio.wait_for(pipe.execute(), timeout=2.0)

            history_vals = [int(v or 0) for v in results[:-1]]
            current_val = int(results[-1] or 0)

            # Need at least 24 non-zero points for meaningful stats
            non_zero = [v for v in history_vals if v > 0]
            if len(non_zero) < 24:
                return 0.0

            mean = sum(non_zero) / len(non_zero)
            variance = sum((v - mean) ** 2 for v in non_zero) / len(non_zero)
            std = math.sqrt(variance)

            if std == 0:
                return 0.0

            z = (current_val - mean) / std
            return round(z, 4)
        except Exception as exc:
            logger.debug("compute_anomaly_score failed: %s", exc)
            return 0.0


class CompromisedTenantDetector:
    """
    Combine threat score + behavior anomaly to detect compromised tenants.
    """

    def __init__(self) -> None:
        self._analytics = BehaviorAnalytics()

    async def detect(self, tenant_id: str, threat_score: int) -> bool:
        """
        Return True if both signals indicate compromise:
          - threat_score > 70
          - behavior z-score > 3.0
        """
        if threat_score <= 70:
            return False
        z = await self._analytics.compute_anomaly_score(tenant_id)
        compromised = z > 3.0
        if compromised:
            logger.warning(
                "COMPROMISED_TENANT_DETECTED tenant_id=%s threat_score=%d z_score=%.2f",
                tenant_id,
                threat_score,
                z,
            )
        return compromised


# ── Singleton ──────────────────────────────────────────────────────────────
_analytics_instance: Optional[BehaviorAnalytics] = None


def get_behavior_analytics() -> BehaviorAnalytics:
    global _analytics_instance
    if _analytics_instance is None:
        _analytics_instance = BehaviorAnalytics()
    return _analytics_instance
