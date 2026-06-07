"""
Spend Circuit Breaker -- Phase 2

Global spend state machine with anomaly detection and optional webhook alerting.

States:
    NORMAL    -- < 80% of GLOBAL_DAILY_BUDGET
    WARNING   -- 80-99% of budget
    FREEZE    -- 100% of budget
    EMERGENCY -- anomaly detected (current-hour > N × recent-avg)

Redis schema:
    cost:global:day:{YYYY-MM-DD}        INCR micro-USD  TTL=25h
    cost:global:hour:{YYYY-MM-DD-HH}    INCR micro-USD  TTL=8d
    spend:frozen                         1               TTL=3600

Env vars:
    COST_GLOBAL_DAILY        (default 500 USD – unchanged from Phase 1)
    COST_ANOMALY_MULTIPLIER  (default 3.0)
    FINANCE_ALERT_WEBHOOK    (optional; no-op when unset)
    ADMIN_API_KEY            (used only by the router, not here)
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone, timedelta
from typing import Optional

logger = logging.getLogger(__name__)

# ── Constants ──────────────────────────────────────────────────────────────
GLOBAL_DAILY_BUDGET: float = float(os.getenv("COST_GLOBAL_DAILY", "500.00"))
COST_ANOMALY_MULTIPLIER: float = float(os.getenv("COST_ANOMALY_MULTIPLIER", "3.0"))
FINANCE_ALERT_WEBHOOK: str = os.getenv("FINANCE_ALERT_WEBHOOK", "")

_MICRO = 1_000_000
_DAY_TTL = 25 * 3600
_HOUR_TTL = 8 * 86_400   # 8 days of hourly data
_FREEZE_TTL = 3600        # 1h freeze

# State constants
NORMAL = "NORMAL"
WARNING = "WARNING"
FREEZE = "FREEZE"
EMERGENCY = "EMERGENCY"


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _today_key() -> str:
    return _now_utc().strftime("%Y-%m-%d")


def _hour_key(dt: Optional[datetime] = None) -> str:
    dt = dt or _now_utc()
    return dt.strftime("%Y-%m-%d-%H")


def _get_redis():
    try:
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        return wrapper.get_raw_client() if wrapper.health.is_available else None
    except Exception:
        return None


class SpendCircuitBreaker:
    """
    Global spend circuit breaker.

    Call check_and_enforce() periodically (e.g. from a background task or
    middleware) to automatically trigger freezes on budget exhaustion or
    anomalous spend.
    """

    # ── State checks ──────────────────────────────────────────────────────

    async def check_global_state(self) -> str:
        """Return current state based on today's global spend vs budget."""
        r = _get_redis()
        if not r:
            return NORMAL  # Fail open when Redis unavailable

        global_key = f"cost:global:day:{_today_key()}"
        try:
            raw = await asyncio.wait_for(r.get(global_key), timeout=0.3)
            spent_usd = int(raw or 0) / _MICRO
        except Exception as exc:
            logger.debug("check_global_state read failed: %s", exc)
            return NORMAL

        pct = spent_usd / max(GLOBAL_DAILY_BUDGET, 0.001)
        if pct >= 1.0:
            return FREEZE
        if pct >= 0.80:
            return WARNING
        return NORMAL

    async def detect_anomaly(self) -> bool:
        """
        Return True if the current hour's spend is anomalously high.

        Algorithm: read last 8 hourly buckets (excluding current), compute
        moving average, flag if current > COST_ANOMALY_MULTIPLIER × avg.
        Returns False when insufficient history.
        """
        r = _get_redis()
        if not r:
            return False

        now = _now_utc()
        # Collect keys for the last 8 completed hours
        history_keys = [
            f"cost:global:hour:{_hour_key(now - timedelta(hours=i))}"
            for i in range(1, 9)
        ]
        current_key = f"cost:global:hour:{_hour_key(now)}"

        try:
            pipe = r.pipeline()
            for k in history_keys:
                pipe.get(k)
            pipe.get(current_key)
            results = await asyncio.wait_for(pipe.execute(), timeout=0.5)

            history_values = [int(v or 0) / _MICRO for v in results[:-1]]
            current_val = int(results[-1] or 0) / _MICRO

            # Need at least 3 data points for meaningful avg
            non_zero = [v for v in history_values if v > 0]
            if len(non_zero) < 3:
                return False

            avg = sum(non_zero) / len(non_zero)
            if avg <= 0:
                return False

            is_anomaly = current_val > COST_ANOMALY_MULTIPLIER * avg
            if is_anomaly:
                logger.warning(
                    "SPEND_ANOMALY_DETECTED current_hour_usd=%.4f avg_usd=%.4f multiplier=%.1f",
                    current_val,
                    avg,
                    COST_ANOMALY_MULTIPLIER,
                )
            return is_anomaly
        except Exception as exc:
            logger.debug("detect_anomaly failed: %s", exc)
            return False

    async def record_hourly_spend(self, cost_usd: float) -> None:
        """Increment the current hour's spend bucket."""
        if cost_usd <= 0:
            return
        r = _get_redis()
        if not r:
            return
        key = f"cost:global:hour:{_hour_key()}"
        micro = int(cost_usd * _MICRO)
        try:
            pipe = r.pipeline()
            pipe.incrby(key, micro)
            pipe.expire(key, _HOUR_TTL)
            await asyncio.wait_for(pipe.execute(), timeout=0.3)
        except Exception as exc:
            logger.debug("record_hourly_spend failed: %s", exc)

    # ── Freeze / unfreeze ─────────────────────────────────────────────────

    async def trigger_freeze(self, reason: str) -> None:
        """Set the global spend freeze flag and alert finance."""
        logger.critical("SPEND_CIRCUIT_BREAKER_TRIGGERED reason=%s", reason)
        r = _get_redis()
        if r:
            try:
                await asyncio.wait_for(
                    r.set("spend:frozen", "1", ex=_FREEZE_TTL),
                    timeout=0.3,
                )
            except Exception as exc:
                logger.warning("trigger_freeze redis set failed: %s", exc)

        # Gather current spend data for the alert
        spend_data: dict = {}
        try:
            r2 = _get_redis()
            if r2:
                raw = await asyncio.wait_for(
                    r2.get(f"cost:global:day:{_today_key()}"), timeout=0.3
                )
                spend_data["spent_usd"] = int(raw or 0) / _MICRO
                spend_data["cap_usd"] = GLOBAL_DAILY_BUDGET
        except Exception:
            pass

        await self.send_finance_alert(reason, spend_data)

    async def send_finance_alert(self, reason: str, spend_data: dict) -> None:
        """POST to FINANCE_ALERT_WEBHOOK; skip gracefully if not configured."""
        if not FINANCE_ALERT_WEBHOOK:
            return
        try:
            import httpx  # type: ignore
            payload = {
                "event": "SPEND_CIRCUIT_BREAKER_TRIGGERED",
                "reason": reason,
                "spend_data": spend_data,
                "timestamp": _now_utc().isoformat(),
            }
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.post(FINANCE_ALERT_WEBHOOK, json=payload)
                resp.raise_for_status()
                logger.info("Finance alert sent: status=%d", resp.status_code)
        except Exception as exc:
            logger.warning("Finance alert failed (non-fatal): %s", exc)

    async def check_and_enforce(self) -> None:
        """Check state + anomaly; trigger freeze if either condition is met."""
        state = await self.check_global_state()
        anomaly = await self.detect_anomaly()

        if state == FREEZE:
            await self.trigger_freeze("global_budget_exhausted")
        elif anomaly:
            await self.trigger_freeze("anomalous_spend_detected")

    async def manual_freeze(self, reason: str) -> None:
        """Operator-initiated global freeze."""
        await self.trigger_freeze(f"manual:{reason}")

    async def manual_unfreeze(self, reason: str) -> None:
        """Remove the global spend freeze."""
        logger.warning("SPEND_CIRCUIT_BREAKER_UNFROZEN reason=%s", reason)
        r = _get_redis()
        if not r:
            return
        try:
            await asyncio.wait_for(r.delete("spend:frozen"), timeout=0.3)
        except Exception as exc:
            logger.warning("manual_unfreeze failed: %s", exc)

    # ── Status ────────────────────────────────────────────────────────────

    async def get_status(self) -> dict:
        """Return a complete status snapshot."""
        r = _get_redis()
        global_spent_usd = 0.0
        frozen = False

        if r:
            try:
                pipe = r.pipeline()
                pipe.get(f"cost:global:day:{_today_key()}")
                pipe.get("spend:frozen")
                results = await asyncio.wait_for(pipe.execute(), timeout=0.3)
                global_spent_usd = int(results[0] or 0) / _MICRO
                frozen = bool(results[1])
            except Exception as exc:
                logger.debug("get_status redis read failed: %s", exc)

        state = await self.check_global_state()
        anomaly = await self.detect_anomaly()

        if frozen:
            state = EMERGENCY if anomaly else FREEZE

        return {
            "state": state,
            "global_spent_usd": round(global_spent_usd, 4),
            "global_cap_usd": GLOBAL_DAILY_BUDGET,
            "pct_used": round(global_spent_usd / max(GLOBAL_DAILY_BUDGET, 0.001) * 100, 2),
            "anomaly_detected": anomaly,
            "frozen": frozen,
        }


# ── Singleton ──────────────────────────────────────────────────────────────
_breaker_instance: Optional[SpendCircuitBreaker] = None


def get_spend_circuit_breaker() -> SpendCircuitBreaker:
    global _breaker_instance
    if _breaker_instance is None:
        _breaker_instance = SpendCircuitBreaker()
    return _breaker_instance
