"""
SLO Tracker — Error Budget Management

Implements Google SRE-style SLO tracking per service/operation.
Each SLO is defined by:
  - slo_name:   unique identifier
  - target:     float (0.0–1.0), e.g. 0.9995 = 99.95%
  - window_days: rolling window (default 30 days)

Error Budget:
  error_budget = 1 - target  (fraction of allowed failures)
  budget_remaining = error_budget - actual_error_rate
  burn_rate = actual_error_rate / error_budget

Burn Rate Alerts (Google SRE Book, Ch. 5):
  fast burn  (2h window)  : burn_rate > 14.4  → SEV-1 (page immediately)
  slow burn  (24h window) : burn_rate > 6.0   → SEV-2 (ticket)
  exhaustion (30d window) : budget_remaining < 0.1  → SEV-3 (review)

SLOs tracked:
  - wallet.debit.success_rate             target=99.95%
  - payment.webhook.processing.p99_ms     target=500ms
  - payment.gateway.success_rate          target=99.5%
  - api.request.success_rate              target=99.9%
  - reconciliation.accuracy               target=100%

Storage: Redis HASH (TTL = window_days + 1 day)
Fallback: In-memory counters (if Redis unavailable)
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class SLODefinition:
    name:        str
    target:      float          # 0.9995 = 99.95%
    window_days: int = 30
    unit:        str = "ratio"  # "ratio" | "latency_ms"
    p99_ms:      Optional[float] = None   # for latency SLOs


@dataclass
class SLOStatus:
    slo_name:         str
    target:           float
    actual:           float
    error_budget:     float      # 1 - target
    budget_consumed:  float      # actual_error_rate / error_budget (%)
    budget_remaining: float      # 1 - budget_consumed (as %)
    burn_rate_1h:     float
    burn_rate_6h:     float
    is_breached:      bool
    alert_level:      str        # "ok" | "slow_burn" | "fast_burn" | "exhausted"
    good_events:      int
    bad_events:       int
    total_events:     int


# Platform SLO definitions — authoritative registry
PLATFORM_SLOS: List[SLODefinition] = [
    SLODefinition(
        name="wallet.debit.success_rate",
        target=0.9995,
        window_days=30,
    ),
    SLODefinition(
        name="payment.gateway.success_rate",
        target=0.995,
        window_days=30,
    ),
    SLODefinition(
        name="api.request.success_rate",
        target=0.999,
        window_days=30,
    ),
    SLODefinition(
        name="reconciliation.accuracy",
        target=1.0,     # Zero tolerance for reconciliation mismatch
        window_days=30,
    ),
    SLODefinition(
        name="webhook.processing.success_rate",
        target=0.999,
        window_days=7,
    ),
]


class SLOTracker:
    """
    Production SLO tracker. Records good/bad events and computes
    error budget burn rates for alerting and dashboards.

    Events are stored in Redis Sorted Sets (score = timestamp).
    Window is enforced by ZRANGEBYSCORE during reads.
    Falls back to in-memory counters if Redis is unavailable.
    """

    def __init__(self, redis=None):
        self._redis = redis
        self._definitions: Dict[str, SLODefinition] = {
            slo.name: slo for slo in PLATFORM_SLOS
        }
        # In-memory fallback
        self._mem_good: Dict[str, int] = {}
        self._mem_bad:  Dict[str, int] = {}

    def register(self, slo: SLODefinition) -> None:
        """Register a custom SLO definition."""
        self._definitions[slo.name] = slo

    async def record_good(self, slo_name: str, count: int = 1) -> None:
        """Record a successful event for this SLO."""
        await self._record(slo_name, "good", count)

    async def record_bad(self, slo_name: str, count: int = 1) -> None:
        """Record a failed event for this SLO. Increments error budget consumption."""
        await self._record(slo_name, "bad", count)
        logger.debug("SLO bad event: slo=%s count=%d", slo_name, count)

    async def _record(self, slo_name: str, kind: str, count: int) -> None:
        key = f"slo:{slo_name}:{kind}"
        ts = time.time()

        if self._redis:
            try:
                pipe = self._redis.pipeline()
                for _ in range(count):
                    pipe.zadd(key, {f"{ts:.6f}:{_}": ts})
                # Auto-expire keys 2x beyond window
                slo = self._definitions.get(slo_name)
                ttl = (slo.window_days + 1) * 86400 if slo else 31 * 86400
                pipe.expire(key, ttl)
                await pipe.execute()
                return
            except Exception as exc:
                logger.warning("SLOTracker Redis write failed: %s", exc)

        # In-memory fallback
        bucket = self._mem_good if kind == "good" else self._mem_bad
        bucket[slo_name] = bucket.get(slo_name, 0) + count

    async def get_status(self, slo_name: str) -> Optional[SLOStatus]:
        """
        Compute current SLO status with error budget and burn rates.
        """
        slo = self._definitions.get(slo_name)
        if not slo:
            logger.warning("SLOTracker: unknown SLO '%s'", slo_name)
            return None

        now = time.time()
        window_s = slo.window_days * 86400

        good_30d, bad_30d = await self._count_events(slo_name, now - window_s, now)
        good_6h, bad_6h   = await self._count_events(slo_name, now - 6 * 3600, now)
        good_1h, bad_1h   = await self._count_events(slo_name, now - 3600, now)

        total_30d = good_30d + bad_30d
        total_6h  = good_6h + bad_6h
        total_1h  = good_1h + bad_1h

        # Actual reliability over 30d window
        actual_30d = good_30d / total_30d if total_30d else 1.0

        # Error budget arithmetic
        error_budget = 1.0 - slo.target
        actual_error_rate_30d = 1.0 - actual_30d

        if error_budget > 0:
            budget_consumed_frac = actual_error_rate_30d / error_budget
        else:
            budget_consumed_frac = float("inf") if actual_error_rate_30d > 0 else 0.0

        # Burn rates (actual_error_rate / error_budget over window)
        err_rate_1h = (bad_1h / total_1h) if total_1h else 0.0
        err_rate_6h = (bad_6h / total_6h) if total_6h else 0.0

        burn_1h = (err_rate_1h / error_budget) if error_budget > 0 else float("inf") if err_rate_1h else 0.0
        burn_6h = (err_rate_6h / error_budget) if error_budget > 0 else float("inf") if err_rate_6h else 0.0

        # Alert classification
        is_breached = actual_30d < slo.target
        budget_remaining = max(0.0, 1.0 - budget_consumed_frac) * 100

        if burn_1h > 14.4 or burn_6h > 6.0:
            alert_level = "fast_burn"
        elif budget_consumed_frac > 0.9:
            alert_level = "exhausted"
        elif burn_6h > 2.0:
            alert_level = "slow_burn"
        else:
            alert_level = "ok"

        return SLOStatus(
            slo_name=slo_name,
            target=slo.target,
            actual=actual_30d,
            error_budget=error_budget,
            budget_consumed=budget_consumed_frac * 100,
            budget_remaining=budget_remaining,
            burn_rate_1h=round(burn_1h, 2),
            burn_rate_6h=round(burn_6h, 2),
            is_breached=is_breached,
            alert_level=alert_level,
            good_events=good_30d,
            bad_events=bad_30d,
            total_events=total_30d,
        )

    async def get_all_statuses(self) -> List[SLOStatus]:
        results = []
        for name in self._definitions:
            s = await self.get_status(name)
            if s:
                results.append(s)
        return results

    async def _count_events(self, slo_name: str, start_ts: float, end_ts: float):
        """Returns (good_count, bad_count) for the given time window."""
        if self._redis:
            try:
                good_key = f"slo:{slo_name}:good"
                bad_key  = f"slo:{slo_name}:bad"
                pipe = self._redis.pipeline()
                pipe.zcount(good_key, start_ts, end_ts)
                pipe.zcount(bad_key,  start_ts, end_ts)
                results = await pipe.execute()
                return int(results[0]), int(results[1])
            except Exception:
                pass

        # In-memory fallback (no time window — approximate)
        good = self._mem_good.get(slo_name, 0)
        bad  = self._mem_bad.get(slo_name, 0)
        return good, bad

    async def export_prometheus_metrics(self) -> str:
        """
        Export all SLO statuses as Prometheus text format.
        Designed for scraping by /metrics endpoint.
        """
        lines = []
        for status in await self.get_all_statuses():
            safe_name = status.slo_name.replace(".", "_").replace("-", "_")
            lines.extend([
                f'slo_actual{{slo="{status.slo_name}"}} {status.actual:.6f}',
                f'slo_target{{slo="{status.slo_name}"}} {status.target:.6f}',
                f'slo_error_budget_remaining_pct{{slo="{status.slo_name}"}} {status.budget_remaining:.2f}',
                f'slo_burn_rate_1h{{slo="{status.slo_name}"}} {status.burn_rate_1h:.4f}',
                f'slo_burn_rate_6h{{slo="{status.slo_name}"}} {status.burn_rate_6h:.4f}',
                f'slo_breached{{slo="{status.slo_name}"}} {1 if status.is_breached else 0}',
            ])
        return "\n".join(lines)


# ── Singleton ──────────────────────────────────────────────────────────────

_tracker: Optional[SLOTracker] = None


def get_slo_tracker(redis=None) -> SLOTracker:
    global _tracker
    if _tracker is None:
        _tracker = SLOTracker(redis=redis)
    return _tracker
