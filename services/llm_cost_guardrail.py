"""
LLM Cost Guardrail -- Phase 3.1

Tracks cost per request and per user per day.
When thresholds are exceeded, downgrades to cheaper model or
reduces max_tokens to contain cost.

Redis schema:
    cost:user:{user_id}:day:{YYYY-MM-DD}  INCR (micro-USD × 1000)  TTL=25h
    cost:global:day:{YYYY-MM-DD}          INCR (micro-USD × 1000)  TTL=25h

Cost is stored as integer micro-USD (multiply USD by 1_000_000) to
allow atomic INCR without float precision issues.
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)

# ── Thresholds ─────────────────────────────────────────────────

# Per-user daily cost budget (USD)
USER_DAILY_BUDGET_FREE       = float(os.getenv("COST_USER_DAILY_FREE",       "0.001"))
USER_DAILY_BUDGET_STARTER    = float(os.getenv("COST_USER_DAILY_STARTER",    "0.10"))
USER_DAILY_BUDGET_PRO        = float(os.getenv("COST_USER_DAILY_PRO",        "1.00"))
USER_DAILY_BUDGET_TEAM       = float(os.getenv("COST_USER_DAILY_TEAM",       "4.00"))
USER_DAILY_BUDGET_BUSINESS   = float(os.getenv("COST_USER_DAILY_BUSINESS",   "8.00"))
USER_DAILY_BUDGET_ENTERPRISE = float(os.getenv("COST_USER_DAILY_ENTERPRISE", "20.00"))

# Per-request cost hard limit (USD) — keyed by plan for accuracy
# AUDIT: Using one global ceiling causes cheap plans to allow expensive calls.
# These map directly to CostCeilings.per_request_usd in plan_config.py.
_PER_REQUEST_CEILING: dict[str, float] = {
    "free":       float(os.getenv("COST_PER_REQUEST_FREE",       "0.001")),
    "starter":    float(os.getenv("COST_PER_REQUEST_STARTER",    "0.005")),
    "pro":        float(os.getenv("COST_PER_REQUEST_PRO",        "0.050")),
    "team":       float(os.getenv("COST_PER_REQUEST_TEAM",       "0.100")),
    "business":   float(os.getenv("COST_PER_REQUEST_BUSINESS",   "0.200")),
    "enterprise": float(os.getenv("COST_PER_REQUEST_ENTERPRISE", "0.500")),
    "default":    float(os.getenv("COST_PER_REQUEST_MAX",        "0.001")),
}

# Kept for backward-compat with any code importing this directly
PER_REQUEST_MAX_COST = _PER_REQUEST_CEILING["default"]

# Global daily budget (USD) -- circuit-break the entire LLM path if hit
GLOBAL_DAILY_BUDGET = float(os.getenv("COST_GLOBAL_DAILY", "500.00"))

# Downgrade threshold: reduce model quality at this % of daily budget used
DOWNGRADE_AT_PCT = float(os.getenv("COST_DOWNGRADE_PCT", "0.80"))  # 80%

_PLAN_BUDGETS = {
    "free":       USER_DAILY_BUDGET_FREE,
    "starter":    USER_DAILY_BUDGET_STARTER,
    "pro":        USER_DAILY_BUDGET_PRO,
    "team":       USER_DAILY_BUDGET_TEAM,
    "pro_plus":   USER_DAILY_BUDGET_TEAM,
    "business":   USER_DAILY_BUDGET_BUSINESS,
    "enterprise": USER_DAILY_BUDGET_ENTERPRISE,
    "default":    USER_DAILY_BUDGET_FREE,
}

# Micro-USD conversion constant
_MICRO = 1_000_000


def _today_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _get_redis():
    """Get Redis via wrapper for health-tracked access."""
    try:
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        return wrapper.get_raw_client() if wrapper.health.is_available else None
    except Exception:
        return None


def _redis_is_degraded() -> bool:
    """Check if Redis is in DEGRADED or UNAVAILABLE state."""
    try:
        from services.redis_client_wrapper import get_redis_wrapper, RedisHealth
        wrapper = get_redis_wrapper()
        return wrapper.health.state != RedisHealth.HEALTHY
    except Exception:
        return True


def _redis_is_unavailable() -> bool:
    """Check if Redis is completely unavailable."""
    try:
        from services.redis_client_wrapper import get_redis_wrapper, RedisHealth
        wrapper = get_redis_wrapper()
        return wrapper.health.state == RedisHealth.UNAVAILABLE
    except Exception:
        return True


class LLMCostGuardrail:
    """
    Track and enforce LLM spend limits.

    Usage (before LLM call):
        guardrail = get_cost_guardrail()
        action = await guardrail.check_and_plan(
            user_id="user:42", plan="pro", estimated_cost_usd=0.005
        )
        # action.allow = True/False
        # action.downgrade_to_tier = "mid" | "cheap" | None
        # action.reduce_max_tokens = 500 | None

    Usage (after LLM call):
        await guardrail.record_actual_cost(user_id="user:42", actual_cost_usd=0.004)
    """

    async def check_and_plan(
        self,
        user_id: Optional[str],
        plan: str = "free",
        estimated_cost_usd: float = 0.005,
    ) -> "GuardrailAction":
        """
        Pre-call check. Returns action describing how to proceed.
        Never blocks unconditionally -- always gives a degraded path.
        Per-request ceiling is plan-specific (not global) to correctly
        enforce cheap plans without penalising enterprise callers.
        """
        per_req_ceiling = _PER_REQUEST_CEILING.get(plan, _PER_REQUEST_CEILING["default"])
        if estimated_cost_usd > per_req_ceiling:
            return GuardrailAction(
                allow=True,
                downgrade_to_tier="cheap",
                reduce_max_tokens=300,
                reason=f"per_request_cost_exceeded ({estimated_cost_usd:.4f} > {per_req_ceiling:.4f})",
            )

        daily_budget = _PLAN_BUDGETS.get(plan, _PLAN_BUDGETS["default"])

        # Redis UNAVAILABLE -> assume 90% budget used, force cheap model
        if _redis_is_unavailable():
            return GuardrailAction(
                allow=True,
                downgrade_to_tier="cheap",
                reduce_max_tokens=300,
                reason="redis_unavailable_assume_near_budget",
            )

        r = _get_redis()
        if not r:
            # Redis degraded but accessible failed -> still force downgrade
            return GuardrailAction(
                allow=True,
                downgrade_to_tier="mid",
                reduce_max_tokens=500,
                reason="redis_degraded_conservative",
            )

        today = _today_key()
        user_key = f"cost:user:{user_id}:day:{today}" if user_id else None
        global_key = f"cost:global:day:{today}"

        try:
            pipe = r.pipeline()
            if user_key:
                pipe.get(user_key)
            pipe.get(global_key)
            results = await asyncio.wait_for(pipe.execute(), timeout=0.3)

            if user_key:
                user_spent_usd = int(results[0] or 0) / _MICRO
                global_spent_usd = int(results[1] or 0) / _MICRO
            else:
                user_spent_usd = 0.0
                global_spent_usd = int(results[0] or 0) / _MICRO

            # Global circuit break
            if global_spent_usd >= GLOBAL_DAILY_BUDGET:
                logger.critical("GLOBAL LLM DAILY BUDGET EXHAUSTED: $%.2f", global_spent_usd)
                return GuardrailAction(
                    allow=False,
                    reason="global_daily_budget_exhausted",
                    downgrade_to_tier="cheap",
                    reduce_max_tokens=200,
                )

            # User budget check
            remaining = daily_budget - user_spent_usd
            usage_pct = user_spent_usd / max(daily_budget, 0.001)

            if usage_pct >= 1.0:
                # Budget exhausted -> allow with maximum downgrade
                return GuardrailAction(
                    allow=True,
                    downgrade_to_tier="cheap",
                    reduce_max_tokens=200,
                    reason=f"user_daily_budget_exhausted ({user_spent_usd:.4f}/{daily_budget:.2f})",
                )

            if usage_pct >= DOWNGRADE_AT_PCT:
                # 80-100% of budget -> downgrade model
                return GuardrailAction(
                    allow=True,
                    downgrade_to_tier="mid" if usage_pct < 0.95 else "cheap",
                    reduce_max_tokens=500,
                    reason=f"user_budget_{int(usage_pct*100)}pct_used",
                )

            return GuardrailAction(allow=True, reason="within_budget")

        except Exception as exc:
            logger.warning("CostGuardrail check failed: %s -- permitting", exc)
            return GuardrailAction(allow=True, reason="check_error_permit")

    async def record_actual_cost(
        self,
        user_id: Optional[str],
        actual_cost_usd: float,
    ) -> None:
        """Atomically record the actual cost after an LLM call completes."""
        if actual_cost_usd <= 0:
            return
        r = _get_redis()
        if not r:
            return

        micro_cost = int(actual_cost_usd * _MICRO)
        today = _today_key()
        _TTL = 25 * 3600  # 25 hours so keys span UTC midnight

        try:
            pipe = r.pipeline()
            if user_id:
                user_key = f"cost:user:{user_id}:day:{today}"
                pipe.incrby(user_key, micro_cost)
                pipe.expire(user_key, _TTL)
            global_key = f"cost:global:day:{today}"
            pipe.incrby(global_key, micro_cost)
            pipe.expire(global_key, _TTL)
            await asyncio.wait_for(pipe.execute(), timeout=0.3)
        except Exception as exc:
            logger.warning("CostGuardrail record failed: %s", exc)

    async def get_user_spend(self, user_id: str) -> dict:
        """Return today's spend for a user (for dashboards / API)."""
        r = _get_redis()
        if not r:
            return {"error": "redis_unavailable"}
        today = _today_key()
        key = f"cost:user:{user_id}:day:{today}"
        try:
            raw = await asyncio.wait_for(r.get(key), timeout=0.3)
            usd = int(raw or 0) / _MICRO
            return {"user_id": user_id, "date": today, "spent_usd": round(usd, 6)}
        except Exception as exc:
            return {"error": str(exc)}

    async def get_global_spend(self) -> dict:
        """Return today's global LLM spend."""
        r = _get_redis()
        if not r:
            return {"error": "redis_unavailable"}
        today = _today_key()
        key = f"cost:global:day:{today}"
        try:
            raw = await asyncio.wait_for(r.get(key), timeout=0.3)
            usd = int(raw or 0) / _MICRO
            return {
                "date": today,
                "global_spent_usd": round(usd, 4),
                "global_budget_usd": GLOBAL_DAILY_BUDGET,
                "pct_used": round(usd / GLOBAL_DAILY_BUDGET * 100, 1),
            }
        except Exception as exc:
            return {"error": str(exc)}


class GuardrailAction:
    """Result of a cost guardrail check."""
    __slots__ = ("allow", "downgrade_to_tier", "reduce_max_tokens", "reason")

    def __init__(
        self,
        allow: bool = True,
        downgrade_to_tier: Optional[str] = None,
        reduce_max_tokens: Optional[int] = None,
        reason: str = "",
    ):
        self.allow = allow
        self.downgrade_to_tier = downgrade_to_tier
        self.reduce_max_tokens = reduce_max_tokens
        self.reason = reason

    def __repr__(self) -> str:
        return (
            f"GuardrailAction(allow={self.allow}, "
            f"tier={self.downgrade_to_tier}, "
            f"max_tokens={self.reduce_max_tokens}, "
            f"reason={self.reason!r})"
        )


_guardrail: Optional[LLMCostGuardrail] = None


def get_cost_guardrail() -> LLMCostGuardrail:
    global _guardrail
    if _guardrail is None:
        _guardrail = LLMCostGuardrail()
    return _guardrail
