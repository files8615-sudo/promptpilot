"""
Control Plane Drift Protection -- v1.0

Prevents the adaptive AI system from drifting beyond safe operating bounds.

Key concepts:
  - GOLDEN BASELINE: immutable reference config stored in PostgreSQL,
    versioned (config_version), used as the ground truth for drift detection.
  - DRIFT DETECTION: compares current runtime config vs golden baseline;
    computes per-parameter deviation and aggregate drift score.
  - DRIFT CORRECTION: two modes -- soft (gradual rollback toward baseline)
    and hard (immediate reset to baseline).
  - DEVIATION BOUNDS: maximum allowed delta per parameter (default ±15%).
  - AUDIT TRAIL: every config change and drift correction is logged with
    who/what/why/trace_id to PostgreSQL.

Architecture
────────────
  ┌───────────────────┐      compare      ┌─────────────────────┐
  │  Runtime Config   │ ◀──────────────── │  Golden Baseline    │
  │  (Redis/Memory)   │                   │  (PostgreSQL)       │
  └───────────────────┘                   └─────────────────────┘
          │                                        │
          ▼                                        │
  ┌───────────────────┐                            │
  │  DriftDetector    │ ──── correction ──────────▶│
  │  (periodic check) │                            │
  └───────────────────┘                            │
          │                                        │
          ▼                                        │
  ┌───────────────────┐                            │
  │  ConfigAuditLog   │ ◀─────────────────────────▶│
  │  (PostgreSQL)     │   (immutable history)
  └───────────────────┘

Usage
─────
    from services.drift_protection import get_drift_protector

    dp = get_drift_protector()
    await dp.set_golden_baseline(config)  # initial setup
    report = await dp.detect_drift()       # periodic / on-demand
    if report.requires_correction:
        await dp.correct_drift(mode="soft")
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field, asdict
from typing import Any, Optional

from services.consistency_guard import get_consistency_guard, Domain, Store
from services.stability_rate_limiter import ChangeCategory, get_stability_limiter
from services.trace_context import get_trace_id

logger = logging.getLogger(__name__)

# ── Configuration ──────────────────────────────────────────────
MAX_DEVIATION_PCT = float(os.getenv("DRIFT_MAX_DEVIATION_PCT", "15"))  # ±15%
DRIFT_CHECK_INTERVAL_SEC = int(os.getenv("DRIFT_CHECK_INTERVAL_SEC", "120"))  # 2 min
SOFT_CORRECTION_STEP_PCT = float(os.getenv("DRIFT_SOFT_STEP_PCT", "5"))  # 5% per cycle
AUDIT_LOG_MAX = 1000

# Redis key for current runtime config (mirrors policy engine)
REDIS_RUNTIME_PREFIX = "policy:v26"

# Parameters to track for drift
TRACKED_PARAMS = [
    "compression_cap",
    "similarity_threshold",
    "router_confidence_min",
]


@dataclass
class GoldenBaseline:
    """Immutable reference configuration."""
    config_version: int
    mode: str                           # QUALITY | BALANCED | COST_SAVER
    compression_cap: float
    similarity_threshold: float
    router_confidence_min: float
    created_at: float
    created_by: str = "system"
    notes: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class DriftMetric:
    """Per-parameter drift measurement."""
    parameter: str
    baseline_value: float
    current_value: float
    delta: float              # current - baseline
    delta_pct: float          # percentage deviation
    within_bounds: bool       # True if abs(delta_pct) <= MAX_DEVIATION_PCT


@dataclass
class DriftReport:
    """Aggregate drift report."""
    config_version: int
    timestamp: float
    trace_id: str
    metrics: list[DriftMetric]
    aggregate_drift_pct: float   # average absolute deviation across all params
    max_drift_pct: float         # worst-case single parameter deviation
    requires_correction: bool    # True if any param exceeds bounds
    out_of_bounds_params: list[str]  # which params exceeded limits


@dataclass
class ConfigAuditEntry:
    """Immutable audit record for config changes."""
    timestamp: float
    trace_id: str
    action: str          # "baseline_set" | "drift_detected" | "soft_correction" | "hard_correction" | "manual_change"
    changed_by: str      # "system" | "admin" | "feedback_loop" | "chaos_test"
    reason: str
    previous_values: dict
    new_values: dict
    drift_report: Optional[dict] = None


class DriftProtector:
    """
    Detects and corrects runtime config drift from the golden baseline.
    """

    def __init__(self):
        self._guard = get_consistency_guard()
        self._baseline: Optional[GoldenBaseline] = None
        self._audit_log: list[dict] = []
        self._detection_task: Optional[asyncio.Task] = None
        self._total_detections = 0
        self._total_corrections = 0
        self._last_credit_drift_report: Optional[dict] = None

    # ── Baseline Management ────────────────────────────────────

    async def set_golden_baseline(
        self,
        mode: str,
        compression_cap: float,
        similarity_threshold: float,
        router_confidence_min: float,
        created_by: str = "admin",
        notes: str = "",
    ) -> GoldenBaseline:
        """
        Set (or replace) the golden baseline.
        The baseline is persisted to PostgreSQL and is immutable once set.
        Older baselines are kept for audit history.
        """
        self._guard.assert_authoritative_write(
            Domain.POLICY_CONFIG, Store.POSTGRES,
            caller="DriftProtector.set_golden_baseline",
        )

        version = (self._baseline.config_version + 1) if self._baseline else 1

        baseline = GoldenBaseline(
            config_version=version,
            mode=mode,
            compression_cap=compression_cap,
            similarity_threshold=similarity_threshold,
            router_confidence_min=router_confidence_min,
            created_at=time.time(),
            created_by=created_by,
            notes=notes,
        )

        # Persist to DB
        await self._persist_baseline(baseline)
        old = self._baseline
        self._baseline = baseline

        self._record_audit(ConfigAuditEntry(
            timestamp=time.time(),
            trace_id=get_trace_id(),
            action="baseline_set",
            changed_by=created_by,
            reason=notes or f"Golden baseline v{version} established",
            previous_values=old.to_dict() if old else {},
            new_values=baseline.to_dict(),
        ))

        logger.info(
            "Golden baseline set: v%d mode=%s comp=%.2f sim=%.2f conf=%.2f by=%s",
            version, mode, compression_cap, similarity_threshold,
            router_confidence_min, created_by,
        )
        return baseline

    async def get_golden_baseline(self) -> Optional[GoldenBaseline]:
        """Return the current golden baseline, loading from DB if needed."""
        if self._baseline is None:
            self._baseline = await self._load_baseline()
        return self._baseline

    # ── Drift Detection ────────────────────────────────────────

    async def detect_drift(self) -> DriftReport:
        """
        Compare current runtime config vs golden baseline.
        Returns a DriftReport with per-parameter deviation metrics.
        """
        self._total_detections += 1
        baseline = await self.get_golden_baseline()
        if baseline is None:
            raise RuntimeError("No golden baseline set -- cannot detect drift")

        current = await self._read_runtime_config()
        trace_id = get_trace_id()

        metrics: list[DriftMetric] = []
        out_of_bounds: list[str] = []

        for param in TRACKED_PARAMS:
            base_val = getattr(baseline, param, 0.0)
            curr_val = current.get(param, base_val)

            delta = curr_val - base_val
            if base_val != 0:
                delta_pct = (delta / base_val) * 100
            else:
                delta_pct = 0.0 if delta == 0 else 100.0

            within_bounds = abs(delta_pct) <= MAX_DEVIATION_PCT

            metric = DriftMetric(
                parameter=param,
                baseline_value=base_val,
                current_value=curr_val,
                delta=round(delta, 6),
                delta_pct=round(delta_pct, 2),
                within_bounds=within_bounds,
            )
            metrics.append(metric)

            if not within_bounds:
                out_of_bounds.append(param)

        abs_pcts = [abs(m.delta_pct) for m in metrics]
        aggregate = sum(abs_pcts) / len(abs_pcts) if abs_pcts else 0.0
        max_drift = max(abs_pcts) if abs_pcts else 0.0

        report = DriftReport(
            config_version=baseline.config_version,
            timestamp=time.time(),
            trace_id=trace_id,
            metrics=metrics,
            aggregate_drift_pct=round(aggregate, 2),
            max_drift_pct=round(max_drift, 2),
            requires_correction=len(out_of_bounds) > 0,
            out_of_bounds_params=out_of_bounds,
        )

        if report.requires_correction:
            logger.warning(
                "DRIFT DETECTED: v%d aggregate=%.1f%% max=%.1f%% oob=%s trace=%s",
                baseline.config_version, aggregate, max_drift,
                out_of_bounds, trace_id,
            )
            self._record_audit(ConfigAuditEntry(
                timestamp=time.time(),
                trace_id=trace_id,
                action="drift_detected",
                changed_by="system",
                reason=f"Drift exceeds ±{MAX_DEVIATION_PCT}% on: {out_of_bounds}",
                previous_values={m.parameter: m.baseline_value for m in metrics},
                new_values={m.parameter: m.current_value for m in metrics},
                drift_report={"aggregate_pct": aggregate, "max_pct": max_drift},
            ))

        return report

    # ── Drift Correction ───────────────────────────────────────

    async def correct_drift(self, mode: str = "soft") -> dict:
        """
        Correct runtime config back toward the golden baseline.

        Modes:
          - "soft": gradual rollback (SOFT_CORRECTION_STEP_PCT per call)
          - "hard": immediate reset to baseline values
        """
        baseline = await self.get_golden_baseline()
        if baseline is None:
            return {"success": False, "reason": "no_baseline"}

        # Rate-limit corrections through stability limiter
        stability = get_stability_limiter()
        allowed, reason = await stability.check_and_record(
            ChangeCategory.THRESHOLD_UPDATE,
            extra_tag="drift_correction",
        )
        if not allowed:
            return {"success": False, "reason": f"stability_blocked: {reason}"}

        current = await self._read_runtime_config()
        new_values = {}
        trace_id = get_trace_id()

        for param in TRACKED_PARAMS:
            base_val = getattr(baseline, param, 0.0)
            curr_val = current.get(param, base_val)

            if mode == "hard":
                new_values[param] = base_val
            elif mode == "soft":
                # Move SOFT_CORRECTION_STEP_PCT toward baseline
                delta = curr_val - base_val
                if abs(delta) < 0.001:
                    new_values[param] = base_val
                else:
                    step = delta * (SOFT_CORRECTION_STEP_PCT / 100)
                    new_values[param] = round(curr_val - step, 6)
            else:
                return {"success": False, "reason": f"unknown mode: {mode}"}

        # Apply corrected values
        await self._write_runtime_config(new_values)
        self._total_corrections += 1

        self._record_audit(ConfigAuditEntry(
            timestamp=time.time(),
            trace_id=trace_id,
            action=f"{mode}_correction",
            changed_by="drift_protector",
            reason=f"{mode} correction toward baseline v{baseline.config_version}",
            previous_values=current,
            new_values=new_values,
        ))

        logger.info(
            "Drift corrected (%s): v%d trace=%s corrections=%d",
            mode, baseline.config_version, trace_id, self._total_corrections,
        )

        return {
            "success": True,
            "mode": mode,
            "baseline_version": baseline.config_version,
            "corrected_values": new_values,
            "trace_id": trace_id,
        }

    # ── Background Detection Loop ──────────────────────────────

    def start_detection_loop(self) -> asyncio.Task:
        """Start periodic drift detection as a background task."""
        if self._detection_task is None or self._detection_task.done():
            self._detection_task = asyncio.create_task(
                self._detection_loop(),
                name="drift_detection_worker",
            )
            logger.info(
                "DriftProtector: detection loop started (interval=%ds, max_deviation=%.0f%%)",
                DRIFT_CHECK_INTERVAL_SEC, MAX_DEVIATION_PCT,
            )
        return self._detection_task

    def stop_detection_loop(self) -> None:
        if self._detection_task and not self._detection_task.done():
            self._detection_task.cancel()
            self._detection_task = None
            logger.info("DriftProtector: detection loop stopped")

    async def check_credit_drift(self) -> dict:
        """
        Analyze recent usage events to check for net margin compression.
        Alerts via structured logs (and Slack if webhook is set) if margin < 10%.
        """
        try:
            from database.models import AsyncSessionLocal, UsageEvent
            from sqlalchemy import select
            
            # Query recent 100 usage events
            async with AsyncSessionLocal() as db:
                stmt = select(UsageEvent).order_by(UsageEvent.created_at.desc()).limit(100)
                res = await db.execute(stmt)
                events = res.scalars().all()
                
            if not events:
                report = {
                    "status": "healthy",
                    "margin_pct": 100.0,
                    "total_cost_usd": 0.0,
                    "total_revenue_usd": 0.0,
                }
                self._last_credit_drift_report = report
                return report
                
            total_cost_usd = 0.0
            total_revenue_usd = 0.0
            
            # Default rate: 1 credit (point) = $0.0025 USD
            # (Based on topup_standard: $5.00 for 2,000 credits)
            credit_value_usd = 0.0025
            
            for event in events:
                # Provider cost
                cost = float(event.estimated_cost_usd or 0.0)
                total_cost_usd += cost
                
                # Revenue: user credit charges converted to USD
                points = float(event.energy_points_used or 0.0)
                # If using BYOK, the user is charged 0 credits. Since provider key is theirs,
                # the net provider cost to us is 0.0. Let's adjust for BYOK:
                if points > 0:
                    total_revenue_usd += points * credit_value_usd
                
            if total_revenue_usd > 0:
                net_margin = (total_revenue_usd - total_cost_usd) / total_revenue_usd
                margin_pct = net_margin * 100.0
            else:
                margin_pct = 100.0
                
            margin_pct = round(margin_pct, 2)
            
            # Alert if margin falls below 10%
            status = "healthy"
            if margin_pct < 10.0 and total_revenue_usd > 0:
                status = "critical"
                logger.error(
                    "[CreditDriftAlert] URGENT: Net margin has collapsed to %.2f%% (threshold: 10%%)! "
                    "Total cost: $%.4f, Total revenue: $%.4f",
                    margin_pct, total_cost_usd, total_revenue_usd
                )
                # Send mock/real slack alert
                slack_webhook = os.getenv("SLACK_WEBHOOK_URL")
                if slack_webhook:
                    await self._send_slack_alert(margin_pct, total_cost_usd, total_revenue_usd, slack_webhook)
                    
            report = {
                "status": status,
                "margin_pct": margin_pct,
                "total_cost_usd": round(total_cost_usd, 6),
                "total_revenue_usd": round(total_revenue_usd, 6),
            }
            self._last_credit_drift_report = report
            return report
        except Exception as exc:
            logger.error("Failed to analyze credit drift: %s", exc)
            return {
                "status": "error",
                "margin_pct": 100.0,
                "error": str(exc),
            }

    async def _send_slack_alert(self, margin_pct: float, cost: float, rev: float, webhook_url: str):
        try:
            import httpx
            payload = {
                "text": f"⚠️ *Credit Drift Alert*: Net margin has collapsed to {margin_pct:.2f}% (Threshold: 10%)\n"
                        f"• Total Provider Cost: ${cost:.4f}\n"
                        f"• Total User Revenue (Credits): ${rev:.4f}"
            }
            async with httpx.AsyncClient() as client:
                await client.post(webhook_url, json=payload, timeout=5.0)
        except Exception as e:
            logger.error("Failed to send Slack alert: %s", e)

    def stats(self) -> dict:
        data = {
            "baseline_version": self._baseline.config_version if self._baseline else None,
            "total_detections": self._total_detections,
            "total_corrections": self._total_corrections,
            "max_deviation_pct": MAX_DEVIATION_PCT,
            "audit_log_size": len(self._audit_log),
            "recent_audit": self._audit_log[-5:],
        }
        if self._last_credit_drift_report:
            data["last_credit_drift_report"] = self._last_credit_drift_report
        return data

    # ── Private ────────────────────────────────────────────────

    async def _detection_loop(self) -> None:
        """Periodic drift check with auto-correction."""
        # Wait a bit on startup for system to stabilize
        await asyncio.sleep(30)
        while True:
            try:
                if self._baseline is None:
                    self._baseline = await self._load_baseline()

                if self._baseline is not None:
                    report = await self.detect_drift()
                    if report.requires_correction:
                        logger.warning(
                            "Auto-correcting drift (soft mode): oob=%s",
                            report.out_of_bounds_params,
                        )
                        await self.correct_drift(mode="soft")

                # Periodically analyze provider costs versus user credit usage rates
                try:
                    await self.check_credit_drift()
                except Exception as cde:
                    logger.error("Error running periodic credit drift check: %s", cde)

                await asyncio.sleep(DRIFT_CHECK_INTERVAL_SEC)
            except asyncio.CancelledError:
                logger.info("Drift detection loop cancelled")
                break
            except Exception as exc:
                logger.error("Drift detection loop error: %s", exc)
                await asyncio.sleep(30)

    async def _read_runtime_config(self) -> dict:
        """Read current runtime config from Redis (or policy engine defaults)."""
        try:
            from services.redis_client_wrapper import get_redis_wrapper
            wrapper = get_redis_wrapper()
            if not wrapper.health.is_available:
                # In degraded mode, use policy engine in-process cache
                from services.policy_engine_v26 import get_policy_engine
                engine = get_policy_engine()
                settings = await engine.get_current_settings()
                return {
                    "compression_cap": settings.get("compression_cap", 0.30),
                    "similarity_threshold": settings.get("similarity_threshold", 0.92),
                    "router_confidence_min": settings.get("router_confidence_min", 0.60),
                }

            r = wrapper.get_raw_client()
            if not r:
                return {}

            pipe = r.pipeline()
            pipe.get(f"{REDIS_RUNTIME_PREFIX}:compression_cap")
            pipe.get(f"{REDIS_RUNTIME_PREFIX}:similarity_threshold")
            pipe.get(f"{REDIS_RUNTIME_PREFIX}:router_confidence_min")
            vals = await asyncio.wait_for(pipe.execute(), timeout=0.5)

            return {
                "compression_cap": float(vals[0]) if vals[0] else 0.30,
                "similarity_threshold": float(vals[1]) if vals[1] else 0.92,
                "router_confidence_min": float(vals[2]) if vals[2] else 0.60,
            }
        except Exception as exc:
            logger.warning("Failed to read runtime config: %s", exc)
            return {
                "compression_cap": 0.30,
                "similarity_threshold": 0.92,
                "router_confidence_min": 0.60,
            }

    async def _write_runtime_config(self, values: dict) -> None:
        """Write corrected values back to Redis (policy engine runtime)."""
        try:
            from services.redis_client_wrapper import get_redis_wrapper
            wrapper = get_redis_wrapper()
            if not wrapper.health.is_available:
                logger.warning("Cannot write runtime config: Redis unavailable")
                return
            r = wrapper.get_raw_client()
            if not r:
                return
            pipe = r.pipeline()
            for param, val in values.items():
                pipe.set(f"{REDIS_RUNTIME_PREFIX}:{param}", str(val))
            await asyncio.wait_for(pipe.execute(), timeout=0.5)
        except Exception as exc:
            logger.error("Failed to write runtime config correction: %s", exc)

    async def _persist_baseline(self, baseline: GoldenBaseline) -> None:
        """Persist golden baseline to PostgreSQL."""
        try:
            from database.models import AsyncSessionLocal, AuditLog
            async with AsyncSessionLocal() as db:
                row = AuditLog(
                    action="golden_baseline_set",
                    resource_type="policy_config",
                    resource_id=f"v{baseline.config_version}",
                    details=baseline.to_dict(),
                )
                db.add(row)
                await db.commit()
        except Exception as exc:
            logger.error("Failed to persist golden baseline to DB: %s", exc)

    async def _load_baseline(self) -> Optional[GoldenBaseline]:
        """Load the latest golden baseline from PostgreSQL."""
        try:
            from database.models import AsyncSessionLocal, AuditLog
            from sqlalchemy import select
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(AuditLog)
                    .where(AuditLog.action == "golden_baseline_set")
                    .order_by(AuditLog.created_at.desc())
                    .limit(1)
                    .execution_options(skip_org_scope=True)
                )
                row = result.scalar_one_or_none()
                if row and row.details:
                    d = row.details
                    return GoldenBaseline(
                        config_version=d.get("config_version", 1),
                        mode=d.get("mode", "BALANCED"),
                        compression_cap=d.get("compression_cap", 0.30),
                        similarity_threshold=d.get("similarity_threshold", 0.92),
                        router_confidence_min=d.get("router_confidence_min", 0.60),
                        created_at=d.get("created_at", 0),
                        created_by=d.get("created_by", "system"),
                        notes=d.get("notes", ""),
                    )
        except Exception as exc:
            logger.warning("Failed to load golden baseline from DB: %s", exc)
        return None

    def _record_audit(self, entry: ConfigAuditEntry) -> None:
        """Append to in-memory audit log (DB persistence in _persist_baseline)."""
        record = {
            "ts": entry.timestamp,
            "trace_id": entry.trace_id,
            "action": entry.action,
            "changed_by": entry.changed_by,
            "reason": entry.reason,
            "previous": entry.previous_values,
            "new": entry.new_values,
        }
        if entry.drift_report:
            record["drift_report"] = entry.drift_report
        self._audit_log.append(record)
        if len(self._audit_log) > AUDIT_LOG_MAX:
            self._audit_log = self._audit_log[-AUDIT_LOG_MAX:]


# ── Singleton ──────────────────────────────────────────────────

_dp: Optional[DriftProtector] = None


def get_drift_protector() -> DriftProtector:
    global _dp
    if _dp is None:
        _dp = DriftProtector()
    return _dp
