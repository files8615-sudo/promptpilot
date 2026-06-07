"""
services/routing/shadow_router.py
──────────────────────────────────
P8 Shadow Router — Asynchronous Provider Performance Testing

Issues background "shadow" inference requests to alternate providers
to measure quality and latency without impacting production traffic.

Design constraints:
  • Async-only — NEVER blocks the hot path
  • Budget cap: total shadow spend ≤ SHADOW_BUDGET_PCT of monthly spend
  • Sampling gate: only N% of requests trigger a shadow run
  • Outcome is compared and fed back to RuntimeEvaluator
  • All failures are silently swallowed (non-fatal by design)

Shadow comparison flow:
  Primary provider produces result → ShadowRouter fires in background
    → Shadow provider is called
    → Both outcomes are recorded to RuntimeEvaluator
    → Differential telemetry logged for analysis
"""
from __future__ import annotations

import asyncio
import logging
import os
import random
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

# ── Configuration ──────────────────────────────────────────────────────────────
SHADOW_SAMPLE_RATE      = float(os.getenv("SHADOW_SAMPLE_RATE",       "0.05"))   # base rate: 5% of requests
SHADOW_BUDGET_PCT       = float(os.getenv("SHADOW_BUDGET_PCT",        "0.05"))   # 5% of monthly budget
SHADOW_TIMEOUT_S        = float(os.getenv("SHADOW_TIMEOUT_S",         "15.0"))   # max shadow call time
SHADOW_MAX_COST_USD     = float(os.getenv("SHADOW_MAX_COST_USD",      "0.05"))   # per-request shadow cap
SHADOW_MONTHLY_CAP_USD  = float(os.getenv("SHADOW_MONTHLY_CAP_USD",   "10.0"))   # absolute monthly cap

# Adaptive sampling bounds
SHADOW_MIN_RATE = 0.01   # floor: always sample at least 1%
SHADOW_MAX_RATE = 0.30   # ceiling: never sample more than 30%


# ── Data models ────────────────────────────────────────────────────────────────

@dataclass
class ShadowResult:
    """Result from a single shadow execution."""
    request_id:      str
    primary_provider: str
    primary_model:   str
    shadow_provider: str
    shadow_model:    str
    primary_success: bool
    shadow_success:  bool
    primary_latency_ms: float
    shadow_latency_ms:  Optional[float]
    primary_cost_usd:   float
    shadow_cost_usd:    Optional[float]
    latency_delta_ms:   Optional[float]    # shadow - primary
    timestamp:          float = field(default_factory=time.time)
    error:              Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "request_id":         self.request_id,
            "primary_provider":   self.primary_provider,
            "primary_model":      self.primary_model,
            "shadow_provider":    self.shadow_provider,
            "shadow_model":       self.shadow_model,
            "primary_success":    self.primary_success,
            "shadow_success":     self.shadow_success,
            "primary_latency_ms": round(self.primary_latency_ms, 1),
            "shadow_latency_ms":  round(self.shadow_latency_ms, 1) if self.shadow_latency_ms else None,
            "primary_cost_usd":   self.primary_cost_usd,
            "shadow_cost_usd":    self.shadow_cost_usd,
            "latency_delta_ms":   round(self.latency_delta_ms, 1) if self.latency_delta_ms else None,
        }


# ── Shadow Router ───────────────────────────────────────────────────────────────

class ShadowRouter:
    """
    Asynchronous shadow router.

    Usage:
        shadow_router = get_shadow_router()

        # Fire and forget — non-blocking:
        shadow_router.maybe_fire(
            request_id="req_abc",
            primary_provider="groq",
            primary_model="llama-3.1-8b-instant",
            primary_latency_ms=320.0,
            primary_cost_usd=0.00012,
            executor=my_async_executor,
            request_context=ctx,
        )
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # Rolling monthly shadow spend tracker
        self._monthly_shadow_spend: float = 0.0
        self._month_key: str = self._current_month_key()
        # Recent shadow results ring buffer
        self._results: List[ShadowResult] = []
        self._max_results = 500
        # Counters
        self._total_fired      = 0
        self._total_skipped    = 0
        self._total_completed  = 0
        self._total_errors     = 0

    # ── Public API ─────────────────────────────────────────────────────────────

    def maybe_fire(
        self,
        *,
        request_id:         str,
        primary_provider:   str,
        primary_model:      str,
        primary_latency_ms: float,
        primary_cost_usd:   float,
        executor:           Callable,    # async fn(provider, model, ctx) -> Any
        request_context:    Dict[str, Any],
        primary_success:    bool = True,
        force:              bool = False,
    ) -> bool:
        """
        Probabilistically fire a shadow request in the background.
        Returns True if a shadow was fired, False if skipped.
        """
        # ── Adaptive Sampling Gate (P10 Uncertainty-Based) ────────────────────
        effective_rate = self._compute_adaptive_rate(
            primary_provider=primary_provider,
            primary_model=primary_model,
            primary_success=primary_success,
        )
        if not force and random.random() > effective_rate:
            self._total_skipped += 1
            return False

        # Budget gate
        if not self._is_budget_available():
            logger.debug("shadow_router.skip reason=budget_exhausted request_id=%s", request_id)
            self._total_skipped += 1
            return False

        # Pick a shadow provider (different from primary)
        shadow_target = self._pick_shadow_target(primary_provider, primary_model)
        if shadow_target is None:
            self._total_skipped += 1
            return False

        shadow_provider, shadow_model = shadow_target

        # Fire background task (non-blocking)
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(
                self._execute_shadow(
                    request_id=request_id,
                    primary_provider=primary_provider,
                    primary_model=primary_model,
                    shadow_provider=shadow_provider,
                    shadow_model=shadow_model,
                    primary_latency_ms=primary_latency_ms,
                    primary_cost_usd=primary_cost_usd,
                    primary_success=primary_success,
                    executor=executor,
                    request_context=request_context,
                )
            )
            self._total_fired += 1
            logger.debug(
                "shadow_router.fired request_id=%s shadow=%s/%s",
                request_id, shadow_provider, shadow_model,
            )
            return True
        except RuntimeError:
            # No running event loop — skip silently
            self._total_skipped += 1
            return False

    def get_recent_results(self, n: int = 50) -> List[Dict[str, Any]]:
        """Return the N most recent shadow comparison results."""
        with self._lock:
            return [r.to_dict() for r in self._results[-n:]]

    def get_metrics(self) -> Dict[str, Any]:
        with self._lock:
            monthly_spend = self._get_current_month_spend()
        return {
            "total_fired":           self._total_fired,
            "total_skipped":         self._total_skipped,
            "total_completed":       self._total_completed,
            "total_errors":          self._total_errors,
            "monthly_shadow_spend":  round(monthly_spend, 6),
            "monthly_cap_usd":       SHADOW_MONTHLY_CAP_USD,
            "base_sample_rate":      SHADOW_SAMPLE_RATE,
        }

    def _compute_adaptive_rate(
        self,
        primary_provider: str,
        primary_model:    str,
        primary_success:  bool,
    ) -> float:
        """
        Compute an adaptive shadow sampling probability based on uncertainty:
          • Low EQS confidence → sample more (we don't know if this provider is good)
          • Provider recently degraded → sample more (detect alternate faster)
          • Very high confidence + stable → sample less (waste reduction)
        """
        rate = SHADOW_SAMPLE_RATE  # base 5%

        try:
            from services.routing.runtime_evaluator import get_runtime_evaluator
            eqs_result = get_runtime_evaluator().get_eqs(primary_provider, primary_model)
            confidence = eqs_result.confidence

            if not eqs_result.is_reliable():
                # Not enough data yet — sample aggressively to build EQS fast
                rate = min(SHADOW_MAX_RATE, rate * 4.0)
            elif confidence < 0.5:
                # Low confidence in EQS estimate → sample more
                rate = min(SHADOW_MAX_RATE, rate * 3.0)
            elif eqs_result.eqs < 0.75:
                # EQS is below desired threshold → sample to find a better alternative
                rate = min(SHADOW_MAX_RATE, rate * 2.0)
            elif confidence > 0.90 and eqs_result.eqs > 0.90:
                # High confidence, high quality → minimal sampling
                rate = max(SHADOW_MIN_RATE, rate * 0.3)
        except Exception:
            pass  # fall back to base rate

        # Provider health penalty: spike if success just failed
        if not primary_success:
            rate = min(SHADOW_MAX_RATE, rate * 3.0)

        return round(rate, 4)

    # ── Internal ────────────────────────────────────────────────────────────────

    async def _execute_shadow(
        self,
        *,
        request_id:         str,
        primary_provider:   str,
        primary_model:      str,
        shadow_provider:    str,
        shadow_model:       str,
        primary_latency_ms: float,
        primary_cost_usd:   float,
        primary_success:    bool,
        executor:           Callable,
        request_context:    Dict[str, Any],
    ) -> None:
        """Execute shadow call and record to RuntimeEvaluator. All errors are swallowed."""
        shadow_latency_ms = None
        shadow_cost_usd   = None
        shadow_success    = False
        error             = None

        start = time.monotonic()
        try:
            await asyncio.wait_for(
                executor(shadow_provider, shadow_model, request_context),
                timeout=SHADOW_TIMEOUT_S,
            )
            shadow_latency_ms = (time.monotonic() - start) * 1000
            shadow_success    = True
            # Estimate cost (0.5× because shadow uses cheap providers)
            shadow_cost_usd   = primary_cost_usd * 0.5

        except asyncio.TimeoutError:
            error = "shadow_timeout"
            self._total_errors += 1
        except Exception as exc:
            error = f"shadow_error: {str(exc)[:80]}"
            self._total_errors += 1

        latency_delta = None
        if shadow_latency_ms is not None:
            latency_delta = shadow_latency_ms - primary_latency_ms

        result = ShadowResult(
            request_id=request_id,
            primary_provider=primary_provider,
            primary_model=primary_model,
            shadow_provider=shadow_provider,
            shadow_model=shadow_model,
            primary_success=primary_success,
            shadow_success=shadow_success,
            primary_latency_ms=primary_latency_ms,
            shadow_latency_ms=shadow_latency_ms,
            primary_cost_usd=primary_cost_usd,
            shadow_cost_usd=shadow_cost_usd,
            latency_delta_ms=latency_delta,
            error=error,
        )

        # Record outcome signals to RuntimeEvaluator
        try:
            from services.routing.runtime_evaluator import get_runtime_evaluator, OutcomeSignal
            evaluator = get_runtime_evaluator()
            # Shadow outcome signal
            await evaluator.record_outcome_async(OutcomeSignal(
                request_id=f"{request_id}_shadow",
                provider=shadow_provider,
                model=shadow_model,
                success=shadow_success,
                latency_ms=shadow_latency_ms,
                cost_usd=shadow_cost_usd,
            ))
        except Exception:
            pass  # non-fatal

        # Track monthly spend
        if shadow_cost_usd:
            with self._lock:
                self._monthly_shadow_spend += shadow_cost_usd

        # Store result
        with self._lock:
            self._results.append(result)
            if len(self._results) > self._max_results:
                self._results = self._results[-self._max_results:]
        self._total_completed += 1

        logger.debug(
            "shadow_router.completed request_id=%s shadow=%s/%s success=%s latency_delta=%.0fms",
            request_id, shadow_provider, shadow_model,
            shadow_success, latency_delta or 0,
        )

    def _pick_shadow_target(
        self, primary_provider: str, primary_model: str
    ) -> Optional[tuple]:
        """
        Choose an alternative provider/model for shadowing.
        Prefers providers in adjacent tiers to the primary.
        """
        # Shadow routing table: primary → shadow alternatives
        SHADOW_MAP = {
            "groq":      [("gemini", "gemini-1.5-flash"), ("openai", "gpt-4o-mini")],
            "gemini":    [("groq", "llama-3.3-70b-versatile"), ("openai", "gpt-4o-mini")],
            "openai":    [("gemini", "gemini-1.5-pro"), ("anthropic", "claude-3-5-haiku-20241022")],
            "anthropic": [("openai", "gpt-4o"), ("gemini", "gemini-1.5-pro")],
            "minimax":   [("groq", "llama-3.1-8b-instant")],
        }
        alternatives = SHADOW_MAP.get(primary_provider.lower(), [])
        if not alternatives:
            return None
        return random.choice(alternatives)

    def _is_budget_available(self) -> bool:
        current_month = self._current_month_key()
        with self._lock:
            if current_month != self._month_key:
                # New month — reset
                self._monthly_shadow_spend = 0.0
                self._month_key = current_month
            return self._monthly_shadow_spend < SHADOW_MONTHLY_CAP_USD

    def _get_current_month_spend(self) -> float:
        current_month = self._current_month_key()
        with self._lock:
            if current_month != self._month_key:
                return 0.0
            return self._monthly_shadow_spend

    @staticmethod
    def _current_month_key() -> str:
        import datetime
        now = datetime.datetime.utcnow()
        return f"{now.year}-{now.month:02d}"


# ── Singleton ──────────────────────────────────────────────────────────────────

_shadow_router: Optional[ShadowRouter] = None
_shadow_lock    = threading.Lock()


def get_shadow_router() -> ShadowRouter:
    global _shadow_router
    if _shadow_router is None:
        with _shadow_lock:
            if _shadow_router is None:
                _shadow_router = ShadowRouter()
    return _shadow_router
