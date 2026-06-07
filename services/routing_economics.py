"""
Routing Economics Engine — Component 5

Margin-aware model routing layered on top of ModelRouter.

The existing ModelRouter picks tier by prompt complexity.
This engine adjusts that decision using economic context:
  - User LTV score        → high-LTV orgs get premium routing
  - Wallet balance        → low balance forces cheap tier
  - Retention probability → churn-risk users get better quality
  - Projected margin      → if margin < floor, downgrade tier
  - Cache state           → if cache hit likely, tier doesn't matter
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

logger = logging.getLogger(__name__)

MARGIN_FLOOR_PCT    = float(os.getenv("ROUTING_MARGIN_FLOOR_PCT", "40"))
LOW_BALANCE_POINTS  = Decimal(os.getenv("ROUTING_LOW_BALANCE_THRESHOLD", "100"))


@dataclass
class UserEconomicContext:
    user_id: str
    plan_code: str
    available_balance: Decimal
    ltv_score: float          # 0.0–1.0  (lifetime value normalised)
    retention_prob: float     # 0.0–1.0  (probability user churns this month)
    monthly_spend_usd: float  # actual LLM cost this month
    monthly_revenue_usd: float
    enforce_downgrade_pct: float = 0.0


@dataclass
class EconomicRoute:
    tier: str                  # cheap | mid | high
    provider: Optional[str]
    model: Optional[str]
    routing_reason: str
    projected_margin_pct: float
    force_compression: bool    # request context compression before routing
    estimated_cost_usd: float = 0.0


class RoutingEconomicsEngine:
    """
    Wraps ModelRouter with economic guardrails.
    Call route_with_economics() instead of ModelRouter.route_for_plan().
    """

    def route_with_economics(
        self,
        raw_input: str,
        mode: str,
        ctx: UserEconomicContext,
        cache_hit_likely: bool = False,
    ) -> EconomicRoute:
        """
        Returns an EconomicRoute that balances quality vs margin.
        Decision tree (highest priority first):
          1. Cache hit likely   → cheap (result same either way)
          2. Balance critically low → cheap + force compression
          3. Negative margin projected → downgrade one tier
          4. High LTV + good retention → allow premium routing
          5. Default → delegate to ModelRouter complexity score
        """
        from services.model_router import get_model_router

        router = get_model_router()
        base_decision = router.route_for_plan(raw_input, ctx.plan_code, mode)
        tier = base_decision.tier
        reason_parts = [f"base_tier={tier}"]
        force_compression = False

        # Rule 1: cache hit likely — tier doesn't matter, use cheap
        if cache_hit_likely:
            tier = "cheap"
            reason_parts.append("cache_hit_likely→cheap")

        # Rule 2: critically low balance
        elif ctx.available_balance < LOW_BALANCE_POINTS:
            tier = "cheap"
            force_compression = True
            reason_parts.append(f"low_balance={ctx.available_balance}→cheap+compress")

        else:
            # Rule 3: projected margin below floor
            proj_margin = self._projected_margin(ctx, base_decision.estimated_cost_usd)
            if proj_margin < MARGIN_FLOOR_PCT and tier == "high":
                tier = "mid"
                reason_parts.append(f"margin_floor={proj_margin:.1f}%→downgrade_to_mid")
            elif proj_margin < 0 and tier == "mid":
                tier = "cheap"
                reason_parts.append(f"negative_margin={proj_margin:.1f}%→downgrade_to_cheap")

            # Rule 3.5: Apply automated provider downgrade probability
            if ctx.enforce_downgrade_pct > 0 and tier != "cheap":
                import random
                if random.random() < ctx.enforce_downgrade_pct:
                    tier = "cheap"
                    reason_parts.append(f"probabilistic_downgrade={ctx.enforce_downgrade_pct*100}%→cheap")

            # Rule 4: high LTV + low churn risk → allow premium
            elif ctx.ltv_score >= 0.80 and ctx.retention_prob >= 0.70 and tier in ("cheap", "mid"):
                if ctx.plan_code in ("pro_plus", "team"):
                    tier = "high"
                    reason_parts.append(f"high_ltv={ctx.ltv_score:.2f}→upgrade_to_high")

        # Get the actual model for chosen tier
        final_decision = router.route(raw_input, mode, force_tier=tier)
        proj_margin = self._projected_margin(ctx, final_decision.estimated_cost_usd)

        return EconomicRoute(
            tier=tier,
            provider=final_decision.primary.provider,
            model=final_decision.primary.model,
            routing_reason=" | ".join(reason_parts),
            projected_margin_pct=proj_margin,
            force_compression=force_compression,
            estimated_cost_usd=final_decision.estimated_cost_usd,
        )

    def compute_ltv_score(self, months_active: int, avg_monthly_revenue_usd: float,
                          plan_upgrades: int) -> float:
        """Normalised LTV score 0.0–1.0. Higher = more valuable customer."""
        if avg_monthly_revenue_usd <= 0:
            return 0.0
        ltv = avg_monthly_revenue_usd * months_active * (1 + 0.1 * plan_upgrades)
        return min(1.0, ltv / 500.0)   # normalise against $500 LTV ceiling

    def compute_retention_prob(self, days_since_last_active: int,
                               requests_last_30d: int, plan_code: str) -> float:
        """Heuristic retention probability 0.0–1.0."""
        if days_since_last_active > 14:
            base = 0.20
        elif days_since_last_active > 7:
            base = 0.50
        else:
            base = 0.80

        activity_bonus = min(0.15, requests_last_30d / 200)
        plan_bonus = {"starter": 0.02, "pro": 0.05, "pro_plus": 0.15, "team": 0.15}.get(plan_code, 0)
        return min(1.0, base + activity_bonus + plan_bonus)

    @staticmethod
    def _projected_margin(ctx: UserEconomicContext, request_cost_usd: float) -> float:
        if ctx.monthly_revenue_usd <= 0:
            return 100.0
        total_cost = ctx.monthly_spend_usd + request_cost_usd
        return (ctx.monthly_revenue_usd - total_cost) / ctx.monthly_revenue_usd * 100


_engine: Optional[RoutingEconomicsEngine] = None


def get_routing_economics() -> RoutingEconomicsEngine:
    global _engine
    if _engine is None:
        _engine = RoutingEconomicsEngine()
    return _engine


# ── V2 Engine public accessors ────────────────────────────────────────────
# These allow any module that already imports from routing_economics to
# upgrade to the full v2 engine without changing their import path.

def get_v2_engine():
    """
    Returns the production-grade AIRoutingEconomicsEngine (v2).
    Preferred over get_routing_economics() for all new code.

    Example::
        from services.routing_economics import get_v2_engine, RoutingRequest
        engine = get_v2_engine()
        decision = engine.decide(RoutingRequest(...))
    """
    try:
        from services.routing.engine import get_routing_engine
        return get_routing_engine()
    except ImportError as exc:
        logger.warning("v2 routing engine unavailable, using legacy: %s", exc)
        return get_routing_economics()


def RoutingRequest(**kwargs):
    """
    Convenience import shim — re-exports v2 RoutingRequest dataclass.
    Allows::
        from services.routing_economics import RoutingRequest
    """
    try:
        from services.routing.engine import RoutingRequest as _RR
        return _RR(**kwargs)
    except ImportError:
        raise ImportError(
            "services.routing.engine is not installed. "
            "Run: pip install -r requirements.txt and ensure services/routing/ exists."
        )
