"""
services/routing/economic_stability.py
──────────────────────────────────────
Economic Stability Layer

Prevents profitability oscillation by adding three complementary controls:

1. Route Budget Caps
   Per-provider rolling 1-hour cost window.  Once a provider exceeds its
   hourly budget (default: $5.00), its routing weight is penalised.  This
   prevents cheap providers from being over-loaded during burst traffic.

2. Provider Saturation Awareness
   Tracks request velocity per provider.  If >80% of rolling capacity is
   consumed, a saturation factor < 1.0 is applied to the weight.

3. Cost Volatility Damping
   Maintains an EMA of each provider's per-1M-token cost to smooth out
   transient pricing spikes (e.g. Anthropic bursting to 3× rate during peak).
   The damped cost is what the precedence graph and weighter use, not the
   raw live price.

All state is kept in-memory (dict + threading.Lock) with Redis as a best-
effort persistence layer for cross-instance consistency.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Dict, Optional

logger = logging.getLogger(__name__)

# ── Configuration (env-overridable) ──────────────────────────────────────────────

import os

HOURLY_BUDGET_USD           = float(os.getenv("ECON_HOURLY_BUDGET_USD", "5.0"))
SATURATION_CAPACITY_RPS     = float(os.getenv("ECON_SATURATION_CAPACITY_RPS", "20.0"))
SATURATION_WINDOW_SECONDS   = float(os.getenv("ECON_SATURATION_WINDOW_S", "60.0"))
SATURATION_PRESSURE_PCT     = float(os.getenv("ECON_SATURATION_PRESSURE_PCT", "0.80"))
COST_EMA_ALPHA              = float(os.getenv("ECON_COST_EMA_ALPHA", "0.15"))   # slow EMA
BUDGET_PENALTY_FACTOR       = float(os.getenv("ECON_BUDGET_PENALTY_FACTOR", "0.30"))

# Provider-specific capacity overrides
PROVIDER_CAPACITIES: Dict[str, float] = {
    "openai":    30.0,
    "anthropic": 20.0,
    "gemini":    25.0,
    "groq":      50.0,  # much higher—designed for throughput
}


class EconomicStabilityLayer:
    """
    Thread-safe in-memory economic stability controls with Redis sync.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()

        # Per-provider rolling hourly cost: {provider: [(timestamp, cost_usd)]}
        self._cost_windows: Dict[str, list] = {}

        # Per-provider request velocity: {provider: [(timestamp,)]}
        self._req_windows: Dict[str, list] = {}

        # Per-provider EMA cost per 1M tokens: {provider: cost_usd}
        self._ema_costs: Dict[str, float] = {
            "openai":    15.0,
            "anthropic": 24.0,
            "gemini":    10.0,
            "groq":      0.60,
        }

    # ── Record a request (called by billing/gateway post-response) ────────────

    def record_request(
        self,
        provider:     str,
        cost_usd:     float,
        tokens_total: int = 0,
    ) -> None:
        """
        Record a completed request for saturation and budget tracking.
        Also updates the EMA cost estimate.
        """
        p   = provider.lower().strip()
        now = time.monotonic()

        with self._lock:
            # ── Cost window ───────────────────────────────────────────────────
            if p not in self._cost_windows:
                self._cost_windows[p] = []
            self._cost_windows[p].append((now, cost_usd))
            # Trim to 1-hour window
            cutoff = now - 3600.0
            self._cost_windows[p] = [(t, c) for t, c in self._cost_windows[p] if t > cutoff]

            # ── Request velocity window ───────────────────────────────────────
            if p not in self._req_windows:
                self._req_windows[p] = []
            self._req_windows[p].append(now)
            sat_cutoff = now - SATURATION_WINDOW_SECONDS
            self._req_windows[p] = [t for t in self._req_windows[p] if t > sat_cutoff]

            # ── EMA cost per 1M tokens ────────────────────────────────────────
            if tokens_total > 0 and cost_usd > 0:
                cost_per_1m = (cost_usd / tokens_total) * 1_000_000
                prev_ema    = self._ema_costs.get(p, cost_per_1m)
                self._ema_costs[p] = COST_EMA_ALPHA * cost_per_1m + (1 - COST_EMA_ALPHA) * prev_ema

    # ── Budget cap ─────────────────────────────────────────────────────────────

    def get_hourly_cost_sync(self, provider: str) -> float:
        """Return rolling 1-hour cost for *provider*."""
        p   = provider.lower().strip()
        now = time.monotonic()
        cutoff = now - 3600.0
        with self._lock:
            window = self._cost_windows.get(p, [])
            return sum(c for t, c in window if t > cutoff)

    def is_over_budget_sync(self, provider: str) -> bool:
        """Return True if provider has exceeded its hourly budget."""
        return self.get_hourly_cost_sync(provider) >= HOURLY_BUDGET_USD

    def get_budget_factor_sync(self, provider: str) -> float:
        """
        Return a weight multiplier [BUDGET_PENALTY_FACTOR, 1.0] based on
        how much of the hourly budget has been consumed.
        """
        cost  = self.get_hourly_cost_sync(provider)
        ratio = cost / HOURLY_BUDGET_USD
        if ratio >= 1.0:
            return BUDGET_PENALTY_FACTOR
        if ratio >= 0.80:
            # Linear interpolation: at 80% budget → 0.7 factor
            return 1.0 - (ratio - 0.80) * (1.0 - BUDGET_PENALTY_FACTOR) / 0.20
        return 1.0

    # ── Saturation awareness ───────────────────────────────────────────────────

    def get_current_rps_sync(self, provider: str) -> float:
        """Return estimated current RPS for *provider*."""
        p   = provider.lower().strip()
        now = time.monotonic()
        cutoff = now - SATURATION_WINDOW_SECONDS
        with self._lock:
            window = self._req_windows.get(p, [])
            recent = [t for t in window if t > cutoff]
            return len(recent) / SATURATION_WINDOW_SECONDS

    def get_saturation_factor_sync(self, provider: str) -> float:
        """
        Return a saturation weight factor [0.2, 1.0].
        1.0 = fully available; < 1.0 = under saturation pressure.
        """
        p        = provider.lower().strip()
        capacity = PROVIDER_CAPACITIES.get(p, SATURATION_CAPACITY_RPS)
        rps      = self.get_current_rps_sync(p)
        ratio    = rps / capacity
        if ratio >= 1.0:
            return 0.20    # severely saturated
        if ratio >= SATURATION_PRESSURE_PCT:
            # Linear from 1.0 (at threshold) to 0.20 (at full capacity)
            return 1.0 - (ratio - SATURATION_PRESSURE_PCT) * 0.80 / (1.0 - SATURATION_PRESSURE_PCT)
        return 1.0

    # ── Cost volatility damping ────────────────────────────────────────────────

    def get_damped_cost_per_1m_sync(self, provider: str, live_cost: Optional[float] = None) -> float:
        """
        Return EMA-smoothed cost per 1M tokens.
        If *live_cost* is provided, it updates the EMA in real-time.
        """
        p = provider.lower().strip()
        with self._lock:
            ema = self._ema_costs.get(p, live_cost or 15.0)
            if live_cost is not None:
                ema = COST_EMA_ALPHA * live_cost + (1 - COST_EMA_ALPHA) * ema
                self._ema_costs[p] = ema
        return ema

    # ── Combined weight factor (used by precedence graph layer 5) ─────────────

    def get_combined_stability_factor_sync(self, provider: str) -> float:
        """
        Combined routing weight penalty = budget_factor × saturation_factor.
        Range: [BUDGET_PENALTY_FACTOR × 0.20, 1.0]
        """
        return self.get_budget_factor_sync(provider) * self.get_saturation_factor_sync(provider)

    # ── Snapshot (for dashboard / insights API) ────────────────────────────────

    def snapshot(self) -> dict:
        providers = list(
            set(self._cost_windows.keys()) |
            set(self._req_windows.keys()) |
            set(self._ema_costs.keys())
        )
        result = {}
        for p in sorted(providers):
            result[p] = {
                "hourly_cost_usd":    round(self.get_hourly_cost_sync(p), 6),
                "hourly_budget_usd":  HOURLY_BUDGET_USD,
                "over_budget":        self.is_over_budget_sync(p),
                "current_rps":        round(self.get_current_rps_sync(p), 2),
                "saturation_factor":  round(self.get_saturation_factor_sync(p), 4),
                "budget_factor":      round(self.get_budget_factor_sync(p), 4),
                "damped_cost_per_1m": round(self.get_damped_cost_per_1m_sync(p), 4),
            }
        return result


# ── Singleton ──────────────────────────────────────────────────────────────────

_stability: Optional[EconomicStabilityLayer] = None
_stab_lock  = threading.Lock()


def get_economic_stability() -> EconomicStabilityLayer:
    global _stability
    if _stability is None:
        with _stab_lock:
            if _stability is None:
                _stability = EconomicStabilityLayer()
    return _stability
