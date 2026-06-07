"""
Profit Analytics -- Phase 8

Tracks per-user economics: revenue, cost, margin.
Used by ops dashboard and automated downgrade frequency tuning.

Metrics computed:
    revenue_inr   -- plan price prorated by days_active
    cost_usd      -- actual LLM spend from usage tracker
    margin_pct    -- (revenue_usd - cost_usd) / revenue_usd * 100
    cost_per_msg  -- cost_usd / messages_sent
    at_risk       -- True if margin < 50% (too expensive)

These are aggregated across all users for the platform P&L view.
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Optional

logger = logging.getLogger(__name__)

# Cost floor to trigger automatic downgrade frequency increase
MARGIN_AT_RISK_THRESHOLD = float(os.getenv("MARGIN_AT_RISK_PCT", "0.50"))  # < 50% margin = at risk

# USD/INR rate (update periodically via env)
USD_TO_INR = float(os.getenv("USD_TO_INR_RATE", "83.0"))


class ProfitAnalytics:
    """
    Compute per-user and aggregate profit metrics.
    All data sourced from Redis -- zero DB queries.
    """

    async def get_user_economics(self, user_id: str, plan_code: str) -> dict:
        """
        Returns economics for a single user for the current billing period.
        """
        from services.plan_config import get_plan_pricing, normalize_plan
        from services.usage_tracker import get_usage_tracker

        plan = normalize_plan(plan_code)
        pricing = get_plan_pricing(plan)
        tracker = get_usage_tracker()
        usage = await tracker.get_usage(user_id)
        monthly_cost_usd = await tracker.get_monthly_cost(user_id)

        revenue_inr = pricing.price_inr
        revenue_usd = pricing.price_usd
        cost_usd = monthly_cost_usd
        cost_inr = cost_usd * USD_TO_INR
        profit_usd = revenue_usd - cost_usd
        margin_pct = (profit_usd / revenue_usd * 100) if revenue_usd > 0 else 100.0

        messages = usage.get("messages", 0)
        cost_per_msg = cost_usd / messages if messages > 0 else 0

        at_risk = margin_pct < (MARGIN_AT_RISK_THRESHOLD * 100) and revenue_usd > 0

        # Compute LTV and Retention probability
        from services.routing_economics import get_routing_economics
        economics_engine = get_routing_economics()
        
        # In production this would query the DB for user history
        months_active = 1  
        plan_upgrades = 0
        days_since_last_active = 0
        
        ltv_score = economics_engine.compute_ltv_score(months_active, revenue_usd, plan_upgrades)
        retention_prob = economics_engine.compute_retention_prob(days_since_last_active, messages, plan)

        return {
            "user_id": user_id,
            "plan": plan,
            "revenue_inr": revenue_inr,
            "revenue_usd": round(revenue_usd, 4),
            "cost_usd": round(cost_usd, 6),
            "cost_inr": round(cost_inr, 4),
            "profit_usd": round(profit_usd, 4),
            "margin_pct": round(margin_pct, 1),
            "messages_sent": messages,
            "cost_per_msg_usd": round(cost_per_msg, 7),
            "cost_per_msg_inr": round(cost_per_msg * USD_TO_INR, 5),
            "at_risk": at_risk,
            "ltv_score": round(ltv_score, 2),
            "retention_prob": round(retention_prob, 2),
            "enforce_downgrade_pct": self._compute_downgrade_pct(margin_pct),
            # Auto-downgrade recommendation
            "recommendation": self._recommendation(plan, margin_pct, cost_per_msg),
        }

    async def get_platform_summary(self, sample_user_ids: list[str]) -> dict:
        """
        Aggregate economics across a sample of users.
        In production, would scan Redis keys -- sampling is sufficient for dashboards.
        """
        from services.redis_client_wrapper import get_redis_wrapper
        from services.plan_enforcement import resolve_user_plan

        results = await asyncio.gather(
            *[self._safe_economics(uid) for uid in sample_user_ids],
            return_exceptions=True,
        )
        valid = [r for r in results if isinstance(r, dict)]

        if not valid:
            return {"error": "no_data"}

        total_revenue = sum(r["revenue_usd"] for r in valid)
        total_cost = sum(r["cost_usd"] for r in valid)
        at_risk_count = sum(1 for r in valid if r["at_risk"])
        avg_margin = (sum(r["margin_pct"] for r in valid) / len(valid)) if valid else 0

        plan_breakdown: dict[str, int] = {}
        for r in valid:
            plan_breakdown[r["plan"]] = plan_breakdown.get(r["plan"], 0) + 1

        return {
            "users_sampled": len(valid),
            "total_revenue_usd": round(total_revenue, 4),
            "total_cost_usd": round(total_cost, 4),
            "total_profit_usd": round(total_revenue - total_cost, 4),
            "avg_margin_pct": round(avg_margin, 1),
            "at_risk_users": at_risk_count,
            "at_risk_pct": round(at_risk_count / len(valid) * 100, 1) if valid else 0,
            "plan_breakdown": plan_breakdown,
            "health": "good" if avg_margin > 60 else ("warning" if avg_margin > 40 else "critical"),
        }

    def _recommendation(self, plan: str, margin_pct: float, cost_per_msg: float) -> str:
        if margin_pct < 0:
            return "URGENT: Increase downgrade frequency immediately. User is loss-making."
        if margin_pct < 30:
            return "Increase downgrade probability by 20%. Force cheap tier more aggressively."
        if margin_pct < 50:
            return "Reduce token caps by 15%. Increase high-tier throttle."
        if cost_per_msg > 0.003:
            return "High per-message cost. Check for reasoning/agent overuse."
        return "Healthy margin. No action needed."

    def _compute_downgrade_pct(self, margin_pct: float) -> float:
        """Returns a probability (0.0 to 1.0) of forcing a downgrade to cheap tier."""
        if margin_pct < 0:
            return 1.0
        if margin_pct < 30:
            return 0.5
        if margin_pct < 50:
            return 0.2
        return 0.0


    async def _safe_economics(self, user_id: str) -> dict:
        try:
            from services.plan_enforcement import resolve_user_plan
            plan = await resolve_user_plan(user_id)
            return await self.get_user_economics(user_id, plan)
        except Exception as exc:
            logger.debug("Economics failed for %s: %s", user_id, exc)
            return {}


_analytics: Optional[ProfitAnalytics] = None


def get_profit_analytics() -> ProfitAnalytics:
    global _analytics
    if _analytics is None:
        _analytics = ProfitAnalytics()
    return _analytics
