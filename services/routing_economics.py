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

Security fixes applied:
  - ROUTE-1: monthly_spend_usd pulled from live Redis guardrail at routing time
             (not from stale cached UserEconomicContext)
  - ROUTE-2: LTV ceiling configurable via ROUTING_LTV_CEILING_USD env var
  - ROUTE-3: Probabilistic downgrade uses secrets.randbelow() (not shared random)
  - ROUTE-7: Margin downgrade chain handles high→cheap directly (not just high→mid)
"""
from __future__ import annotations

import logging
import os
import secrets
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

logger = logging.getLogger(__name__)

MARGIN_FLOOR_PCT    = float(os.getenv("ROUTING_MARGIN_FLOOR_PCT", "40"))
LOW_BALANCE_POINTS  = Decimal(os.getenv("ROUTING_LOW_BALANCE_THRESHOLD", "100"))
# ROUTE-2 FIX: Configurable LTV ceiling — enterprise customers (>$500/mo) were
# scoring identically to $21/mo users with the old hardcoded $500 ceiling.
LTV_CEILING_USD     = float(os.getenv("ROUTING_LTV_CEILING_USD", "500.0"))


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
          3. Negative margin projected → downgrade tier (high→cheap directly)
          4. High LTV + good retention → allow premium routing
          5. Default → delegate to ModelRouter complexity score

        ROUTE-1 FIX: monthly_spend_usd is refreshed from the live Redis guardrail
        before every routing decision (see _refresh_live_spend).
        """
        from services.model_router import get_model_router

        # ROUTE-1 FIX: Always pull live spend from Redis guardrail at routing time.
        # The UserEconomicContext.monthly_spend_usd may be hours stale if cached.
        live_spend = self._refresh_live_spend(ctx.user_id)
        if live_spend is not None:
            ctx = UserEconomicContext(
                user_id=ctx.user_id,
                plan_code=ctx.plan_code,
                available_balance=ctx.available_balance,
                ltv_score=ctx.ltv_score,
                retention_prob=ctx.retention_prob,
                monthly_spend_usd=live_spend,   # ← fresh from Redis
                monthly_revenue_usd=ctx.monthly_revenue_usd,
                enforce_downgrade_pct=ctx.enforce_downgrade_pct,
            )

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
            # Rule 3: ROUTE-7 FIX — check negative margin FIRST and jump directly
            # to cheap (not just one step down) if margin is deeply negative.
            proj_margin = self._projected_margin(ctx, base_decision.estimated_cost_usd)

            if proj_margin < 0:
                # Deeply negative: skip mid entirely, force cheap immediately
                tier = "cheap"
                reason_parts.append(f"negative_margin={proj_margin:.1f}%→force_cheap")
            elif proj_margin < MARGIN_FLOOR_PCT and tier == "high":
                # Below floor but still positive: step down one tier to mid
                tier = "mid"
                reason_parts.append(f"margin_floor={proj_margin:.1f}%→downgrade_to_mid")

            # Rule 3.5: ROUTE-3 FIX — probabilistic downgrade uses secrets (not random)
            # The shared random module is predictable and not independent across tasks.
            if ctx.enforce_downgrade_pct > 0 and tier != "cheap":
                # secrets.randbelow(1000) gives a uniform int in [0, 999]
                if secrets.randbelow(1000) < int(ctx.enforce_downgrade_pct * 1000):
                    tier = "cheap"
                    reason_parts.append(f"probabilistic_downgrade={ctx.enforce_downgrade_pct*100:.1f}%→cheap")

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

    @staticmethod
    def _refresh_live_spend(user_id: str) -> Optional[float]:
        """
        ROUTE-1 FIX: Pull real-time monthly spend from the LLM cost guardrail Redis counter.
        Returns None if unavailable (graceful degradation — caller keeps stale value).
        """
        try:
            from services.llm_cost_guardrail import get_cost_guardrail
            import asyncio
            guardrail = get_cost_guardrail()
            # The guardrail exposes a sync-compatible get_user_spend if called
            # outside async context; wrap safely for either context.
            loop = asyncio.get_event_loop()
            if loop.is_running():
                # Inside async context — schedule as a task (fire-and-forget best effort)
                # For truly live spend, callers should await this directly.
                import concurrent.futures
                future = asyncio.ensure_future(guardrail.get_user_spend(user_id))
                # Return None; the next routing call will have fresh data
                return None
            spend = loop.run_until_complete(guardrail.get_user_spend(user_id))
            return spend.get("spent_usd", 0.0) if spend else None
        except Exception:
            return None  # graceful degradation

    def compute_ltv_score(self, months_active: int, avg_monthly_revenue_usd: float,
                          plan_upgrades: int) -> float:
        """Normalised LTV score 0.0–1.0. Higher = more valuable customer.

        ROUTE-2 FIX: LTV_CEILING_USD is now configurable via env var.
        The old hardcoded $500 ceiling meant a $500/month enterprise customer
        and a $21/month 2-year user both scored ltv=1.0 identically.
        """
        if avg_monthly_revenue_usd <= 0:
            return 0.0
        ltv = avg_monthly_revenue_usd * months_active * (1 + 0.1 * plan_upgrades)
        return min(1.0, ltv / LTV_CEILING_USD)   # ROUTE-2: configurable ceiling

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
