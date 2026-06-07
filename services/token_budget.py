"""
Token Budget Gate -- v2.2.0 Betterment B

Predicts the cost of an optimization loop BEFORE running it.

Formula:
    Cost_est = (tokens_input × N_loops) + (avg_output_tokens × N_loops)

If Cost_est exceeds the user's plan budget:
    - Auto-trigger the Compressor first to shrink the input, OR
    - Downgrade mode (ARCHITECT -> PRO, PRO -> FAST)

This prevents the system from silently over-spending on complex prompts
for users on constrained plans.
"""
from __future__ import annotations

import logging
import os
import re
from typing import Literal

logger = logging.getLogger(__name__)

# ── Configuration ─────────────────────────────────────────────
# Average output tokens produced by the LLM per optimization iteration.
AVG_OUTPUT_TOKENS = int(os.getenv("TOKEN_BUDGET_AVG_OUTPUT", "400"))

# Approximate cost per 1k tokens in USD (blended across cheap/mid/high tiers).
COST_PER_1K_TOKENS = float(os.getenv("TOKEN_BUDGET_COST_PER_1K", "0.002"))

# Number of optimization iterations per mode.
MODE_LOOP_MAP: dict[str, int] = {
    "fast": 1,
    "auto": 2,
    "pro": 3,
    "architect": 5,
}

# Per-plan token budget caps per single request (total tokens across all loops).
# Override via env vars: TOKEN_BUDGET_FREE, TOKEN_BUDGET_STARTER, etc.
PLAN_BUDGETS: dict[str, int] = {
    "free":         int(os.getenv("TOKEN_BUDGET_FREE",         "4000")),
    "starter":      int(os.getenv("TOKEN_BUDGET_STARTER",      "8000")),
    "pro":          int(os.getenv("TOKEN_BUDGET_PRO",          "20000")),
    "team":         int(os.getenv("TOKEN_BUDGET_TEAM",         "60000")),
    "pro_plus":     int(os.getenv("TOKEN_BUDGET_TEAM",         "60000")),
    "enterprise":   int(os.getenv("TOKEN_BUDGET_ENTERPRISE",   "60000")),
    "unlimited":    int(os.getenv("TOKEN_BUDGET_UNLIMITED",    "999999")),
}

# Mode downgrade chain: when over-budget, step down through this sequence.
MODE_DOWNGRADE_CHAIN: list[str] = ["architect", "pro", "auto", "fast"]


def _count_tokens(text: str) -> int:
    """
    v2.4.0: Delegate to unified token counter for consistency.
    Falls back to local estimate if import fails.
    """
    try:
        from services.token_counter import count_tokens
        return count_tokens(text)
    except ImportError:
        words = len(re.findall(r"\S+", text))
        return max(1, int(words * 1.3))


class TokenBudgetGate:
    """
    Pre-flight cost estimator that decides whether to:
      1. Proceed as-is
      2. Compress first, then proceed
      3. Downgrade mode to stay within plan budget

    Usage:
        gate = TokenBudgetGate()
        decision = gate.evaluate(prompt, mode="architect", plan="starter")
        # decision.action in ("proceed", "compress_first", "downgrade_mode")
    """

    def predict_cost(
        self,
        prompt: str,
        mode: str,
        plan: str = "starter",
    ) -> dict:
        """
        Returns a budget analysis dict:
        {
            "tokens_input": int,
            "n_loops": int,
            "estimated_total_tokens": int,
            "estimated_cost_usd": float,
            "plan_budget_tokens": int,
            "over_budget": bool,
            "budget_utilization_pct": float,
        }
        """
        mode_key = mode.lower()
        n_loops = MODE_LOOP_MAP.get(mode_key, 2)
        tokens_in = _count_tokens(prompt)
        estimated_total = (tokens_in + AVG_OUTPUT_TOKENS) * n_loops
        estimated_cost_usd = (estimated_total / 1000.0) * COST_PER_1K_TOKENS

        plan_key = plan.lower()
        plan_budget = PLAN_BUDGETS.get(plan_key, PLAN_BUDGETS["starter"])
        over_budget = estimated_total > plan_budget
        utilization_pct = round((estimated_total / max(plan_budget, 1)) * 100, 1)

        return {
            "tokens_input": tokens_in,
            "n_loops": n_loops,
            "estimated_total_tokens": estimated_total,
            "estimated_cost_usd": round(estimated_cost_usd, 6),
            "plan_budget_tokens": plan_budget,
            "over_budget": over_budget,
            "budget_utilization_pct": utilization_pct,
        }

    def evaluate(
        self,
        prompt: str,
        mode: str,
        plan: str = "starter",
    ) -> dict:
        """
        Full evaluation: predicts cost and returns an action recommendation.

        Returns:
        {
            "action": "proceed" | "compress_first" | "downgrade_mode",
            "recommended_mode": str,          # same or lower mode
            "compress_first": bool,
            "prediction": dict,               # full cost prediction
            "reason": str,
        }
        """
        prediction = self.predict_cost(prompt, mode, plan)

        if not prediction["over_budget"]:
            return {
                "action": "proceed",
                "recommended_mode": mode,
                "compress_first": False,
                "prediction": prediction,
                "reason": f"Within budget ({prediction['budget_utilization_pct']}% of plan cap).",
            }

        # Over budget: first try compressing to bring token count down.
        # Estimate compressed token count at 60% of original (conservative).
        compressed_token_est = int(prediction["tokens_input"] * 0.60)
        compressed_total = (compressed_token_est + AVG_OUTPUT_TOKENS) * prediction["n_loops"]
        plan_budget = prediction["plan_budget_tokens"]

        if compressed_total <= plan_budget:
            logger.info(
                "TokenBudgetGate: over-budget for mode=%s plan=%s "
                "(%s tokens). Recommending compress_first.",
                mode, plan, prediction["estimated_total_tokens"],
            )
            return {
                "action": "compress_first",
                "recommended_mode": mode,
                "compress_first": True,
                "prediction": prediction,
                "reason": (
                    f"Estimated {prediction['estimated_total_tokens']} tokens exceeds "
                    f"plan cap {plan_budget}. Pre-compression should bring this within budget."
                ),
            }

        # Compression alone isn't enough -- try downgrading mode.
        mode_key = mode.lower()
        downgraded_mode = self._next_lower_mode(mode_key)

        if downgraded_mode and downgraded_mode != mode_key:
            logger.info(
                "TokenBudgetGate: compress_first still over-budget. "
                "Downgrading mode %s -> %s for plan=%s.",
                mode, downgraded_mode, plan,
            )
            return {
                "action": "downgrade_mode",
                "recommended_mode": downgraded_mode,
                "compress_first": True,
                "prediction": prediction,
                "reason": (
                    f"Even with compression, estimated tokens exceed plan cap. "
                    f"Mode downgraded from '{mode}' to '{downgraded_mode}'."
                ),
            }

        # Last resort: fail-closed 402 rejection
        logger.warning(
            "TokenBudgetGate: over-budget but no downgrade available for mode=%s plan=%s. Rejecting (fail-closed).",
            mode, plan,
        )
        return {
            "action": "reject",
            "recommended_mode": None,
            "compress_first": False,
            "prediction": prediction,
            "reason": "cost_budget_exceeded",
        }

    @staticmethod
    def _next_lower_mode(mode: str) -> str | None:
        """Return the next cheaper mode in the downgrade chain."""
        try:
            idx = MODE_DOWNGRADE_CHAIN.index(mode)
            if idx < len(MODE_DOWNGRADE_CHAIN) - 1:
                return MODE_DOWNGRADE_CHAIN[idx + 1]
        except ValueError:
            pass
        return None


# ── Singleton ─────────────────────────────────────────────────
_gate: TokenBudgetGate | None = None


def get_token_budget_gate() -> TokenBudgetGate:
    global _gate
    if _gate is None:
        _gate = TokenBudgetGate()
    return _gate
