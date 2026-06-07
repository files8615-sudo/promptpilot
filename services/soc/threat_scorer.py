"""
Threat Scorer -- Phase 2 SOC

Accumulates per-tenant threat scores in Redis and triggers auto-freeze when
the score crosses critical thresholds.

Redis schema:
    soc:threat:{tenant_id}:score   INTEGER 0-100   TTL=3600
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Optional

logger = logging.getLogger(__name__)

_MICRO = 1_000_000
_SCORE_TTL = 3_600  # 1 hour

# Rule weights (points added per event type, capped at 100)
SCORE_RULES: dict[str, int] = {
    "auth_failure":         20,
    "bypass_attempt":       40,
    "rate_limit_exceeded":  15,
    "cross_tenant_access":  50,
    "privilege_escalation": 45,
    "token_reuse":          30,
    "billing_anomaly":      25,
    "suspicious_user_agent": 10,
    "admin_freeze":          0,   # manual action, no score contribution
}


def _get_redis():
    try:
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        return wrapper.get_raw_client() if wrapper.health.is_available else None
    except Exception:
        return None


class ThreatScorer:
    """
    Accumulate threat scores per tenant and take automated action
    when thresholds are crossed.
    """

    async def record_event(self, tenant_id: str, event_type: str) -> int:
        """
        Add the event's weight to the tenant's threat score.

        Returns the new score (or the previous score on Redis error).
        """
        points = SCORE_RULES.get(event_type, 10)
        if points <= 0:
            return await self.get_score(tenant_id)

        r = _get_redis()
        if not r:
            return 0

        key = f"soc:threat:{tenant_id}:score"
        try:
            pipe = r.pipeline()
            pipe.incrby(key, points)
            pipe.expire(key, _SCORE_TTL)
            results = await asyncio.wait_for(pipe.execute(), timeout=0.3)
            new_score = min(int(results[0] or 0), 100)

            # Clamp at 100 in Redis too
            if new_score == 100:
                await asyncio.wait_for(r.set(key, 100, ex=_SCORE_TTL), timeout=0.3)

            await self.check_and_act(tenant_id, new_score)
            return new_score
        except Exception as exc:
            logger.warning("ThreatScorer record_event failed: %s", exc)
            return 0

    async def get_score(self, tenant_id: str) -> int:
        """Return the current threat score for a tenant (0 if missing)."""
        r = _get_redis()
        if not r:
            return 0
        key = f"soc:threat:{tenant_id}:score"
        try:
            raw = await asyncio.wait_for(r.get(key), timeout=0.3)
            return min(int(raw or 0), 100)
        except Exception:
            return 0

    async def get_all_scores(self) -> dict:
        """
        SCAN for all soc:threat:*:score keys and return {tenant_id: score}.
        """
        r = _get_redis()
        if not r:
            return {}
        scores: dict[str, int] = {}
        try:
            cursor = 0
            while True:
                cursor, keys = await asyncio.wait_for(
                    r.scan(cursor, match="soc:threat:*:score", count=100),
                    timeout=1.0,
                )
                for raw_key in keys:
                    key_str = raw_key.decode() if isinstance(raw_key, bytes) else raw_key
                    # Extract tenant_id from "soc:threat:{tenant_id}:score"
                    parts = key_str.split(":")
                    if len(parts) >= 4:
                        tenant_id = ":".join(parts[2:-1])
                        raw_val = await asyncio.wait_for(r.get(raw_key), timeout=0.3)
                        scores[tenant_id] = min(int(raw_val or 0), 100)
                if cursor == 0:
                    break
        except Exception as exc:
            logger.warning("get_all_scores scan failed: %s", exc)
        return scores

    async def check_and_act(self, tenant_id: str, score: int) -> None:
        """Automatically disable tenants whose score crosses critical thresholds."""
        if score > 90:
            logger.critical(
                "THREAT_SCORE_CRITICAL tenant_id=%s score=%d -- auto-disabling entity",
                tenant_id,
                score,
            )
            try:
                from shared_state import disable_entity  # type: ignore
                disable_entity(tenant_id)
            except Exception as exc:
                logger.warning("disable_entity failed: %s", exc)
        elif score > 70:
            logger.warning(
                "THREAT_SCORE_HIGH tenant_id=%s score=%d",
                tenant_id,
                score,
            )


# ── Singleton ──────────────────────────────────────────────────────────────
_scorer_instance: Optional[ThreatScorer] = None


def get_threat_scorer() -> ThreatScorer:
    global _scorer_instance
    if _scorer_instance is None:
        _scorer_instance = ThreatScorer()
    return _scorer_instance
