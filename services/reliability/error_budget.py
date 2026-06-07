"""
Error Budget Tracker — Multiwindow burn-rate alerting per Google SRE book.

Computes remaining error budget for each service and fires alerts when
burn rate exceeds 2x (warning) or 5x (critical) the sustainable rate.

Burn Rate Definition:
  A burn rate of 1.0 means the error budget will be exhausted exactly at
  the end of the SLO window. A burn rate of 2.0 means it will be exhausted
  in half the window. Enterprise SRE teams alert at:
    - 5x burn rate over 1 hour    (fast exhaustion — page immediately)
    - 2x burn rate over 6 hours   (steady drain — page within 15 min)
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)

_BURN_RATE_FAST_THRESHOLD = float(os.getenv("BURN_RATE_FAST_THRESHOLD", "5.0"))
_BURN_RATE_SLOW_THRESHOLD = float(os.getenv("BURN_RATE_SLOW_THRESHOLD", "2.0"))

# ── Data classes ──────────────────────────────────────────────────────────────


@dataclass
class BudgetReading:
    service: str
    target_pct: float
    window_days: int
    # Current compliance data (from SLO tracker or Redis cache)
    good_requests: int
    total_requests: int

    @property
    def actual_pct(self) -> float:
        if self.total_requests == 0:
            return 100.0
        return (self.good_requests / self.total_requests) * 100.0

    @property
    def allowed_error_rate(self) -> float:
        return (100.0 - self.target_pct) / 100.0

    @property
    def actual_error_rate(self) -> float:
        if self.total_requests == 0:
            return 0.0
        return (self.total_requests - self.good_requests) / self.total_requests

    @property
    def budget_consumed_pct(self) -> float:
        if self.allowed_error_rate == 0:
            return 0.0
        return min(100.0, (self.actual_error_rate / self.allowed_error_rate) * 100.0)

    @property
    def budget_remaining_pct(self) -> float:
        return max(0.0, 100.0 - self.budget_consumed_pct)


@dataclass
class BurnRateAlert:
    service: str
    window_hours: int
    burn_rate: float
    threshold: float
    budget_remaining_pct: float
    severity: str    # 'WARNING' | 'CRITICAL'
    message: str


@dataclass
class ErrorBudgetReport:
    service: str
    target_pct: float
    actual_pct: float
    budget_consumed_pct: float
    budget_remaining_pct: float
    burn_rate_1h: float
    burn_rate_6h: float
    alert_fast_burn: bool     # 5x over 1h
    alert_slow_burn: bool     # 2x over 6h
    status: str               # 'healthy' | 'at_risk' | 'critical'
    generated_at: str

    def to_dict(self) -> dict:
        return {
            "service": self.service,
            "target_pct": self.target_pct,
            "actual_pct": round(self.actual_pct, 4),
            "budget_consumed_pct": round(self.budget_consumed_pct, 2),
            "budget_remaining_pct": round(self.budget_remaining_pct, 2),
            "burn_rate_1h": round(self.burn_rate_1h, 2),
            "burn_rate_6h": round(self.burn_rate_6h, 2),
            "alert_fast_burn": self.alert_fast_burn,
            "alert_slow_burn": self.alert_slow_burn,
            "status": self.status,
            "generated_at": self.generated_at,
        }


# ── Error Budget Tracker ───────────────────────────────────────────────────────


class ErrorBudgetTracker:
    """
    Computes error budget status from SLO tracker Redis cache.

    Reads cached SLO status written by SLOManagementService.evaluate_slo()
    (key pattern: slo:status:{slo_name}) and maps them to the ServiceSLO catalog.
    Falls back gracefully if Redis or DB is unavailable.
    """

    def __init__(self, redis_client=None):
        self._redis = redis_client
        self._fast_threshold = _BURN_RATE_FAST_THRESHOLD
        self._slow_threshold = _BURN_RATE_SLOW_THRESHOLD

    def set_redis(self, redis_client) -> None:
        self._redis = redis_client

    def _compute_burn_rate(self, actual_error_rate: float, allowed_error_rate: float) -> float:
        """Compute burn rate multiple (1.0 = sustainable, >1 = burning budget)."""
        if allowed_error_rate <= 0:
            return 0.0
        return actual_error_rate / allowed_error_rate

    def _determine_status(self, budget_remaining_pct: float, alert_fast: bool, alert_slow: bool) -> str:
        if alert_fast or budget_remaining_pct < 10:
            return "critical"
        if alert_slow or budget_remaining_pct < 25:
            return "at_risk"
        return "healthy"

    async def compute_budget_from_slo_cache(self, service: str) -> Optional[ErrorBudgetReport]:
        """
        Reads cached SLO status from Redis and returns error budget report.
        Returns None if no cached data is available.
        """
        from services.reliability.slo_catalog import get_slo_for_service

        slo_def = get_slo_for_service(service)
        if not slo_def:
            logger.warning("error_budget: no SLO defined for service=%s", service)
            return None

        # Try to read from Redis SLO cache (written by SLOManagementService)
        cached_data: Optional[dict] = None
        if self._redis:
            try:
                import json
                # Try matching service names to SLO registry names
                service_to_slo_name = {
                    "billing": "billing_durability",
                    "routing": "failover_recovery",
                    "events": "queue_durability",
                    "auth": "wallet_correctness",   # closest proxy
                    "control_plane": "reconciliation_drift",
                    "semantic_cache": "inference_latency",
                    "api": "inference_latency",
                }
                slo_name = service_to_slo_name.get(service, service)
                raw = await self._redis.get(f"slo:status:{slo_name}")
                if raw:
                    cached_data = json.loads(raw)
            except Exception as exc:
                logger.debug("error_budget: redis read failed for service=%s: %s", service, exc)

        # Build report from cached or synthetic data
        if cached_data:
            good = cached_data.get("good_count", 0)
            total = cached_data.get("total_count", 1) or 1
            burn_1h = cached_data.get("burn_rate_1h", 0.0)
            burn_6h = cached_data.get("burn_rate_6h", 0.0)
            budget_remaining = cached_data.get("error_budget_remaining_pct", 100.0)
            budget_consumed = cached_data.get("error_budget_consumed_pct", 0.0)
            actual_pct = cached_data.get("current_pct", 100.0)
        else:
            # No cache — return ideal state (prevents false alarms on cold start)
            good, total = 1000, 1000
            burn_1h = burn_6h = 0.0
            budget_remaining = 100.0
            budget_consumed = 0.0
            actual_pct = 100.0

        allowed_error_rate = slo_def.allowed_error_rate

        alert_fast = burn_1h > self._fast_threshold
        alert_slow = burn_6h > self._slow_threshold

        if alert_fast:
            logger.warning(
                "ERROR_BUDGET_FAST_BURN service=%s burn_rate_1h=%.2f threshold=%.2f budget_remaining=%.1f%%",
                service, burn_1h, self._fast_threshold, budget_remaining,
            )
        if alert_slow:
            logger.warning(
                "ERROR_BUDGET_SLOW_BURN service=%s burn_rate_6h=%.2f threshold=%.2f budget_remaining=%.1f%%",
                service, burn_6h, self._slow_threshold, budget_remaining,
            )

        status = self._determine_status(budget_remaining, alert_fast, alert_slow)

        return ErrorBudgetReport(
            service=service,
            target_pct=slo_def.availability_target_pct,
            actual_pct=actual_pct,
            budget_consumed_pct=budget_consumed,
            budget_remaining_pct=budget_remaining,
            burn_rate_1h=burn_1h,
            burn_rate_6h=burn_6h,
            alert_fast_burn=alert_fast,
            alert_slow_burn=alert_slow,
            status=status,
            generated_at=datetime.now(timezone.utc).isoformat(),
        )

    async def compute_all_budgets(self) -> list[ErrorBudgetReport]:
        """Compute error budget report for all services in the catalog."""
        from services.reliability.slo_catalog import get_all_services
        reports = []
        for service in get_all_services():
            try:
                report = await self.compute_budget_from_slo_cache(service)
                if report:
                    reports.append(report)
            except Exception as exc:
                logger.error("error_budget: compute failed for service=%s: %s", service, exc)
        return reports

    async def get_summary(self) -> dict:
        """Return a summary dict suitable for the health score API."""
        reports = await self.compute_all_budgets()
        critical = [r for r in reports if r.status == "critical"]
        at_risk = [r for r in reports if r.status == "at_risk"]
        return {
            "total_services": len(reports),
            "healthy": len([r for r in reports if r.status == "healthy"]),
            "at_risk": len(at_risk),
            "critical": len(critical),
            "critical_services": [r.service for r in critical],
            "at_risk_services": [r.service for r in at_risk],
            "all_reports": [r.to_dict() for r in reports],
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    async def get_worst_burn_rate(self) -> float:
        """Return the highest burn rate across all services (for health score)."""
        reports = await self.compute_all_budgets()
        if not reports:
            return 0.0
        return max(max(r.burn_rate_1h, r.burn_rate_6h) for r in reports)


# ── Singleton ──────────────────────────────────────────────────────────────────

_tracker_instance: Optional[ErrorBudgetTracker] = None


def get_error_budget_tracker() -> ErrorBudgetTracker:
    global _tracker_instance
    if _tracker_instance is None:
        _tracker_instance = ErrorBudgetTracker()
    return _tracker_instance
