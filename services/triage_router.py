"""
services/triage_router.py -- Adaptive Triage & Trade-off Policy
================================================================

System 1: Intelligent Routing (Adaptive Triage)
    Uses the existing ModelRouter._classify() heuristic to categorize prompts
    into Utility / Standard / Reasoning tiers, each with a tailored ExecutionPlan
    that controls refiner usage, safety depth, model tier, and iteration count.

System 2: Dynamic Trade-off Policy (Pareto Frontier)
    Three named policies -- speed_demon, budget_watcher, gold_standard --
    override the default plan to prioritize latency, cost, or quality.

Integration:
    Called from PromptSuggestionAgent.run() BEFORE mode resolution.
    Returns an ExecutionPlan that replaces hard-coded mode_iterations dict.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

logger = logging.getLogger(__name__)


# ── Enums ──────────────────────────────────────────────────────────────────

class TriageTier(str, Enum):
    UTILITY   = "utility"     # Score 0.00–0.25: trivial tasks
    STANDARD  = "standard"    # Score 0.25–0.70: normal complexity
    REASONING = "reasoning"   # Score 0.70–1.00: expert-level

class TradeoffMode(str, Enum):
    AUTO           = "auto"
    SPEED_DEMON    = "speed_demon"
    BUDGET_WATCHER = "budget_watcher"
    GOLD_STANDARD  = "gold_standard"

class SafetyDepth(str, Enum):
    REGEX_ONLY   = "regex_only"    # Phase 1 only (PII + injection regex)
    STANDARD     = "standard"      # Phase 1 + Phase 2 (regex unsafe patterns)
    FULL         = "full"          # Phase 1 + Phase 2 + LLM classifier


# ── Execution Plan ─────────────────────────────────────────────────────────

@dataclass
class ExecutionPlan:
    """
    The output of the triage router -- consumed by the pipeline to decide
    how much compute to spend on this specific prompt.
    """
    tier: TriageTier
    complexity_score: float

    # Refiner controls
    skip_refiner: bool = False
    refiner_cache_ttl: int = 3600          # seconds; 1h default
    compress_data_only: bool = True        # only compress "data" segments, not "code"

    # Safety controls
    safety_depth: SafetyDepth = SafetyDepth.STANDARD

    # Model tier (maps to model_router tier names)
    model_tier: str = "mid"                # "cheap" | "mid" | "high"

    # Optimization iterations
    iterations: int = 2

    # Trade-off policy that produced this plan
    tradeoff_mode: TradeoffMode = TradeoffMode.AUTO

    # Failure store warning (System 3)
    failure_warning: Optional[str] = None
    forced_gold_standard: bool = False

    @property
    def summary(self) -> dict:
        return {
            "tier": self.tier.value,
            "complexity_score": self.complexity_score,
            "skip_refiner": self.skip_refiner,
            "safety_depth": self.safety_depth.value,
            "model_tier": self.model_tier,
            "iterations": self.iterations,
            "tradeoff_mode": self.tradeoff_mode.value,
            "failure_warning": self.failure_warning,
        }


# ── Triage Thresholds ──────────────────────────────────────────────────────
from config.settings import get_settings

settings = get_settings()
UTILITY_CEILING   = settings.triage_utility_ceiling
REASONING_FLOOR   = settings.triage_reasoning_floor


# ── Triage Router ──────────────────────────────────────────────────────────

class TriageRouter:
    """
    Classifies a prompt's complexity and produces an ExecutionPlan.

    The classifier reuses ModelRouter._classify() -- a sub-millisecond
    heuristic based on word count, technical vocabulary density, and
    structural signals.  No LLM call, no network I/O.
    """

    def __init__(self):
        self._classifier = None  # lazy-loaded

    def _get_classifier(self):
        if self._classifier is None:
            from services.model_router import get_model_router
            self._classifier = get_model_router()
        return self._classifier

    def triage(
        self,
        raw_prompt: str,
        mode: str = "auto",
        tradeoff_mode: str = "auto",
        domain: str = "",
    ) -> ExecutionPlan:
        """
        Classify prompt and produce an ExecutionPlan.

        Parameters
        ----------
        raw_prompt      The user's raw input text.
        mode            fast | pro | architect | auto
        tradeoff_mode   auto | speed_demon | budget_watcher | gold_standard
        domain          Domain context (e.g., "devops", "medical")
        """
        router = self._get_classifier()
        score = router.classify_complexity(raw_prompt, mode)

        # Determine triage tier
        tier = self._score_to_tier(score)

        # Build base plan from tier
        plan = self._build_plan(tier, score, mode)

        # Apply trade-off policy override
        policy = TradeoffMode(tradeoff_mode) if tradeoff_mode in TradeoffMode.__members__.values() else TradeoffMode.AUTO
        if policy == TradeoffMode.AUTO:
            # Infer policy from tier
            if tier == TriageTier.UTILITY:
                policy = TradeoffMode.SPEED_DEMON
            elif tier == TriageTier.REASONING:
                policy = TradeoffMode.GOLD_STANDARD
        plan = self._apply_policy(plan, policy)

        logger.info(
            "triage: score=%.3f tier=%s policy=%s model_tier=%s refiner=%s safety=%s iters=%d",
            score, tier.value, plan.tradeoff_mode.value, plan.model_tier,
            "skip" if plan.skip_refiner else "on",
            plan.safety_depth.value, plan.iterations,
        )

        return plan

    def _score_to_tier(self, score: float) -> TriageTier:
        if score < UTILITY_CEILING:
            return TriageTier.UTILITY
        if score >= REASONING_FLOOR:
            return TriageTier.REASONING
        return TriageTier.STANDARD

    def _build_plan(self, tier: TriageTier, score: float, mode: str) -> ExecutionPlan:
        """Build the default plan based on triage tier."""

        if tier == TriageTier.UTILITY:
            return ExecutionPlan(
                tier=tier,
                complexity_score=score,
                skip_refiner=True,
                safety_depth=SafetyDepth.REGEX_ONLY,
                model_tier="cheap",
                iterations=0,
                compress_data_only=False,
            )

        if tier == TriageTier.REASONING:
            return ExecutionPlan(
                tier=tier,
                complexity_score=score,
                skip_refiner=False,
                safety_depth=SafetyDepth.FULL,
                model_tier="high",
                iterations=5 if mode == "architect" else 3,
                compress_data_only=True,
            )

        # STANDARD tier
        return ExecutionPlan(
            tier=tier,
            complexity_score=score,
            skip_refiner=False,
            safety_depth=SafetyDepth.STANDARD,
            model_tier="mid",
            iterations=2 if mode == "fast" else 3,
            compress_data_only=True,
        )

    def _apply_policy(self, plan: ExecutionPlan, policy: TradeoffMode) -> ExecutionPlan:
        """Override plan fields based on trade-off policy."""
        plan.tradeoff_mode = policy

        if policy == TradeoffMode.SPEED_DEMON:
            plan.skip_refiner = True
            plan.safety_depth = SafetyDepth.REGEX_ONLY
            plan.model_tier = "cheap"
            plan.iterations = 0
            plan.refiner_cache_ttl = 3600

        elif policy == TradeoffMode.BUDGET_WATCHER:
            plan.refiner_cache_ttl = 14400  # 4h
            plan.model_tier = min_tier(plan.model_tier, "mid")  # cap at mid
            plan.iterations = max(1, plan.iterations - 1)
            plan.compress_data_only = False  # aggressive compression

        elif policy == TradeoffMode.GOLD_STANDARD:
            plan.skip_refiner = False
            plan.safety_depth = SafetyDepth.FULL
            plan.model_tier = "high"
            plan.iterations = max(plan.iterations, 3)
            plan.compress_data_only = True

        return plan


def min_tier(a: str, b: str) -> str:
    """Return the cheaper of two tiers."""
    order = {"cheap": 0, "mid": 1, "high": 2}
    return a if order.get(a, 1) <= order.get(b, 1) else b


# ── Singleton ──────────────────────────────────────────────────────────────

_triage: Optional[TriageRouter] = None

def get_triage_router() -> TriageRouter:
    global _triage
    if _triage is None:
        _triage = TriageRouter()
    return _triage
