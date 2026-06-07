"""
services/routing/usage_forecaster.py
──────────────────────────────────────
P8 Usage Forecaster — ROI & Savings Projection Engine

Computes projected cost savings, margin improvements, and quality
retention by comparing Outcome-Based Routing against two baselines:

  Baseline A — Static Routing:
    Route 100% of traffic to the most capable model (GPT-4o or Claude)
    regardless of complexity or quality signals.

  Baseline B — Pure Heuristic Routing:
    Escalate based purely on static complexity scoring thresholds,
    without observing actual quality outcomes.

  Our System — Outcome-Based Routing:
    Start cheap, record EQS signals, escalate only when evidence
    indicates quality is insufficient.

Output:
  UsageForecastReport with per-scenario cost, quality, and savings.
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# ── Provider cost constants (per 1M tokens, blended input+output) ──────────────
# These can be overridden via the EconomicStabilityLayer for live pricing

PROVIDER_COST_PER_1M: Dict[str, float] = {
    "groq/llama-3.1-8b-instant":            0.10,
    "groq/llama-3.3-70b-versatile":         0.60,
    "gemini/gemini-1.5-flash":              0.35,
    "gemini/gemini-1.5-pro":               3.50,
    "openai/gpt-4o-mini":                  0.60,
    "openai/gpt-4o":                      15.00,
    "anthropic/claude-3-5-haiku-20241022":  1.25,
    "anthropic/claude-3-5-sonnet-20241022": 15.00,
}

# Outcome-based routing: blended cost assumptions by quality tier
OUTCOME_ROUTING_COST_MIX = {
    "cheap_pct":     0.65,   # 65% requests handled by cheap tier
    "mid_pct":       0.28,   # 28% by mid tier (with quality validation)
    "high_pct":      0.07,   # only 7% need premium escalation
    "cheap_cost":    0.10,   # $/1M tokens (groq llama-8b)
    "mid_cost":      0.60,   # $/1M tokens (blended groq-70b + gemini-flash)
    "high_cost":    15.00,   # $/1M tokens (gpt-4o / claude-3.5-sonnet)
}

# Static routing: 100% to premium
STATIC_ROUTING_COST = 15.00  # $/1M tokens (gpt-4o or claude)

# Heuristic routing: complexity-driven split (over-escalates)
HEURISTIC_ROUTING_COST_MIX = {
    "cheap_pct":  0.30,
    "mid_pct":    0.45,
    "high_pct":   0.25,   # heuristic over-escalates ~3× vs outcome-based
    "cheap_cost": 0.10,
    "mid_cost":   1.00,
    "high_cost":  15.00,
}

# Quality assumptions (success rate for each strategy)
QUALITY_ASSUMPTIONS = {
    "outcome_based":  0.94,  # evidence-driven escalation → high quality
    "heuristic":      0.91,  # slightly lower — random mismatch
    "static_premium": 0.96,  # best quality but expensive
}


# ── Data models ────────────────────────────────────────────────────────────────

@dataclass
class ScenarioEstimate:
    """Cost and quality estimate for a single routing strategy."""
    name:               str
    blended_cost_per_1m: float    # $/1M tokens
    quality_rate:        float    # 0.0–1.0 expected success rate
    monthly_cost_usd:    float    # projected monthly spend
    margin_pct:          float    # (revenue - cost) / revenue × 100

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name":               self.name,
            "blended_cost_per_1m": round(self.blended_cost_per_1m, 4),
            "quality_rate":       round(self.quality_rate, 4),
            "monthly_cost_usd":   round(self.monthly_cost_usd, 2),
            "margin_pct":         round(self.margin_pct, 2),
        }


@dataclass
class UsageForecastReport:
    """
    Complete comparative ROI report.
    Shows savings of our Outcome-Based strategy vs both baselines.
    """
    outcome_based:          ScenarioEstimate
    heuristic_baseline:     ScenarioEstimate
    static_baseline:        ScenarioEstimate

    # Savings vs static (most relevant for business case)
    savings_vs_static_usd:  float
    savings_vs_static_pct:  float

    # Savings vs heuristic
    savings_vs_heuristic_usd: float
    savings_vs_heuristic_pct:  float

    # Quality delta (outcome-based vs pure heuristic)
    quality_delta_vs_heuristic: float   # percentage points

    # Margin improvement
    margin_improvement_vs_static: float   # percentage points

    # Confidence
    data_driven:            bool   # True if based on live EQS data
    monthly_tokens_m:       float  # projected tokens in millions
    computed_at:            float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "outcome_based":          self.outcome_based.to_dict(),
            "heuristic_baseline":     self.heuristic_baseline.to_dict(),
            "static_baseline":        self.static_baseline.to_dict(),
            "savings": {
                "vs_static_usd":      round(self.savings_vs_static_usd, 2),
                "vs_static_pct":      round(self.savings_vs_static_pct, 2),
                "vs_heuristic_usd":   round(self.savings_vs_heuristic_usd, 2),
                "vs_heuristic_pct":   round(self.savings_vs_heuristic_pct, 2),
            },
            "quality_delta_vs_heuristic": round(self.quality_delta_vs_heuristic, 4),
            "margin_improvement_vs_static": round(self.margin_improvement_vs_static, 2),
            "data_driven":            self.data_driven,
            "monthly_tokens_m":       round(self.monthly_tokens_m, 2),
            "computed_at":            self.computed_at,
        }


# ── Forecaster ─────────────────────────────────────────────────────────────────

class UsageForecaster:
    """
    Computes comparative ROI projections for the Outcome-Based routing strategy.

    Usage:
        forecaster = get_usage_forecaster()
        report = forecaster.forecast(
            monthly_revenue_usd=5000.0,
            monthly_tokens_m=100.0,      # 100M tokens/month
        )
        print(report.savings_vs_static_usd)   # → ~$1,400/month saved
    """

    def forecast(
        self,
        monthly_revenue_usd:  float,
        monthly_tokens_m:     float = 100.0,
        use_live_eqs:         bool  = True,
    ) -> UsageForecastReport:
        """
        Generate a forecast report.

        Args:
            monthly_revenue_usd:  Monthly revenue in USD (for margin calculation).
            monthly_tokens_m:     Projected monthly token volume in millions.
            use_live_eqs:         If True, attempts to pull live escalation rates
                                  from RuntimeEvaluator to refine the outcome-based
                                  cost mix; falls back to defaults if unavailable.
        """
        cost_mix = dict(OUTCOME_ROUTING_COST_MIX)

        # Refine with live data if available
        if use_live_eqs:
            live_mix = self._derive_live_cost_mix()
            if live_mix:
                cost_mix.update(live_mix)

        # ── Outcome-Based ──────────────────────────────────────────────────────
        ob_blended = self._blended_cost(cost_mix)
        ob_monthly  = ob_blended * monthly_tokens_m
        ob_margin   = self._margin_pct(monthly_revenue_usd, ob_monthly)
        ob_quality  = QUALITY_ASSUMPTIONS["outcome_based"]

        # ── Heuristic Baseline ─────────────────────────────────────────────────
        heur_blended = self._blended_cost(HEURISTIC_ROUTING_COST_MIX)
        heur_monthly  = heur_blended * monthly_tokens_m
        heur_margin   = self._margin_pct(monthly_revenue_usd, heur_monthly)
        heur_quality  = QUALITY_ASSUMPTIONS["heuristic"]

        # ── Static Premium Baseline ────────────────────────────────────────────
        static_monthly = STATIC_ROUTING_COST * monthly_tokens_m
        static_margin  = self._margin_pct(monthly_revenue_usd, static_monthly)
        static_quality = QUALITY_ASSUMPTIONS["static_premium"]

        # ── Build report ───────────────────────────────────────────────────────
        outcome_est  = ScenarioEstimate("Outcome-Based Routing",  ob_blended,    ob_quality,    ob_monthly,    ob_margin)
        heuristic_est = ScenarioEstimate("Pure Heuristic Routing", heur_blended, heur_quality, heur_monthly, heur_margin)
        static_est   = ScenarioEstimate("Static Premium Routing",  STATIC_ROUTING_COST, static_quality, static_monthly, static_margin)

        savings_vs_static     = static_monthly - ob_monthly
        savings_static_pct    = (savings_vs_static / static_monthly * 100) if static_monthly > 0 else 0
        savings_vs_heuristic  = heur_monthly - ob_monthly
        savings_heuristic_pct = (savings_vs_heuristic / heur_monthly * 100) if heur_monthly > 0 else 0

        return UsageForecastReport(
            outcome_based=outcome_est,
            heuristic_baseline=heuristic_est,
            static_baseline=static_est,
            savings_vs_static_usd=savings_vs_static,
            savings_vs_static_pct=savings_static_pct,
            savings_vs_heuristic_usd=savings_vs_heuristic,
            savings_vs_heuristic_pct=savings_heuristic_pct,
            quality_delta_vs_heuristic=ob_quality - heur_quality,
            margin_improvement_vs_static=ob_margin - static_margin,
            data_driven=use_live_eqs and bool(self._derive_live_cost_mix()),
            monthly_tokens_m=monthly_tokens_m,
        )

    def provider_cost_table(self) -> List[Dict[str, Any]]:
        """Return the full provider cost reference table."""
        return [
            {"provider_model": k, "cost_per_1m_usd": v}
            for k, v in sorted(PROVIDER_COST_PER_1M.items(), key=lambda x: x[1])
        ]

    # ── Internal ────────────────────────────────────────────────────────────────

    @staticmethod
    def _blended_cost(mix: Dict[str, float]) -> float:
        """Calculate blended $/1M-tokens from a tier mix dict."""
        return (
            mix["cheap_pct"] * mix["cheap_cost"] +
            mix["mid_pct"]   * mix["mid_cost"] +
            mix["high_pct"]  * mix["high_cost"]
        )

    @staticmethod
    def _margin_pct(revenue: float, cost: float) -> float:
        if revenue <= 0:
            return 0.0
        margin = (revenue - cost) / revenue * 100
        return max(-999.0, margin)

    def _derive_live_cost_mix(self) -> Optional[Dict[str, float]]:
        """
        Pull live escalation statistics from RuntimeEvaluator to estimate
        the actual high-tier escalation rate, and adjust the cost mix.
        """
        try:
            from services.routing.runtime_evaluator import get_runtime_evaluator
            evaluator = get_runtime_evaluator()
            metrics   = evaluator.get_metrics()
            total_out = metrics.get("total_outcomes_recorded", 0)
            total_esc = metrics.get("total_escalations_advised", 0)

            if total_out < 50:
                return None  # not enough data yet

            actual_high_pct = min(0.50, total_esc / total_out)  # cap at 50%
            remaining       = 1.0 - actual_high_pct
            cheap_pct       = min(0.75, remaining * 0.70)
            mid_pct         = remaining - cheap_pct

            return {
                "cheap_pct":  round(cheap_pct, 3),
                "mid_pct":    round(mid_pct, 3),
                "high_pct":   round(actual_high_pct, 3),
                "cheap_cost": OUTCOME_ROUTING_COST_MIX["cheap_cost"],
                "mid_cost":   OUTCOME_ROUTING_COST_MIX["mid_cost"],
                "high_cost":  OUTCOME_ROUTING_COST_MIX["high_cost"],
            }
        except Exception:
            return None


# ── Singleton ──────────────────────────────────────────────────────────────────

_forecaster: Optional[UsageForecaster] = None


def get_usage_forecaster() -> UsageForecaster:
    global _forecaster
    if _forecaster is None:
        _forecaster = UsageForecaster()
    return _forecaster
