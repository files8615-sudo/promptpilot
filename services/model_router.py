"""
Model Router -- Phase 1.5

Routes requests to cheap/mid/high models based on complexity.
Reduces LLM cost by 30–70% by avoiding high-cost models for simple queries.

Complexity Classification:
- simple  -> groq/llama-3.1-8b-instant   (~$0.0001/1k tokens)
- medium  -> groq/llama-3.3-70b-versatile (~$0.0008/1k tokens)
- complex -> openai/gpt-4o-mini OR claude-3-5-sonnet (fallback chain)

Classifier uses lightweight heuristics (no ML model, no API call):
- Word count
- Technical vocabulary density
- Structural complexity signals
- Mode override (architect -> always complex)
"""
from __future__ import annotations

import os
import re
import random
import logging
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)


# ── Model tiers (cheapest -> most capable) ─────────────────────

@dataclass
class ModelSpec:
    provider: str
    model: str
    cost_per_1k_tokens: float  # USD, approximate blended input+output
    max_output_tokens: int
    tier: str  # "cheap" | "mid" | "high"
    latency_ms_p50: int  # approximate p50 latency


CHEAP_MODELS: list[ModelSpec] = [
    ModelSpec("groq", "llama-3.1-8b-instant", 0.0001, 800, "cheap", 180),
    ModelSpec("groq", "gemma2-9b-it", 0.0002, 800, "cheap", 200),
]

MID_MODELS: list[ModelSpec] = [
    ModelSpec("groq", "llama-3.3-70b-versatile", 0.0008, 1200, "mid", 400),
    ModelSpec("groq", "mixtral-8x7b-32768", 0.0006, 1000, "mid", 350),
]

HIGH_MODELS: list[ModelSpec] = [
    ModelSpec("openai", "gpt-4o-mini", 0.0015, 2000, "high", 800),
    ModelSpec("anthropic", "claude-3-5-haiku-20241022", 0.0010, 2000, "high", 700),
    ModelSpec("groq", "llama-3.3-70b-versatile", 0.0008, 1500, "high", 400),  # cost-aware fallback
]


# ── Technical vocabulary that signals complexity ───────────────

_COMPLEX_SIGNALS = re.compile(
    r"\b(architect|distributed|microservice|kubernetes|k8s|consensus|byzantine|"
    r"concurren|transaction|isolation|sharding|replication|circuit.breaker|"
    r"deadlock|race.condition|throughput|latency|scalab|resilien|fault.toleran|"
    r"authentication|authorization|encryption|compliance|regulation|audit|"
    r"machine.learning|neural|transformer|embedding|vector|llm|fine.tun)\b",
    re.IGNORECASE,
)

_MEDIUM_SIGNALS = re.compile(
    r"\b(api|database|cache|queue|worker|deploy|docker|redis|sql|async|"
    r"integration|pipeline|performance|optimize|debug|refactor|pattern|"
    r"design|implement|build|create|analyze|compare|evaluate)\b",
    re.IGNORECASE,
)


@dataclass
class RoutingDecision:
    tier: str           # "cheap" | "mid" | "high"
    primary: ModelSpec
    fallback_chain: list[ModelSpec]
    complexity_score: float
    reason: str
    estimated_cost_usd: float  # for a 500-token output


class ModelRouter:
    """
    Route a request to the appropriate model tier.

    Usage:
        router = get_model_router()
        decision = router.route(
            raw_input="Explain what a variable is",
            mode="fast",
            force_tier=None,
        )
        # Use decision.primary.provider and .model for the LLM call
        # On failure, iterate decision.fallback_chain
    """

    def __init__(
        self,
        force_cheap_below_score: float = 0.25,
        force_high_above_score: float = 0.70,
    ):
        self.force_cheap_below = force_cheap_below_score
        self.force_high_above = force_high_above_score

    def route(
        self,
        raw_input: str,
        mode: str = "auto",
        force_tier: Optional[str] = None,
        preferred_provider: Optional[str] = None,
    ) -> RoutingDecision:
        """
        Classify complexity and return the optimal model + fallback chain.

        Parameters
        ----------
        raw_input          The user's request text.
        mode               fast | pro | architect | auto
        force_tier         Override classification: "cheap" | "mid" | "high"
        preferred_provider Preferred provider name (honoured if in selected tier).
        """
        # Mode overrides classification
        if mode == "architect" and not force_tier:
            force_tier = "high"
        elif mode == "fast" and not force_tier:
            force_tier = "cheap"

        complexity_score = self._classify(raw_input, mode) if not force_tier else 0.0
        tier = force_tier or self._score_to_tier(complexity_score)
        reason = self._reason(raw_input, mode, complexity_score, tier)

        primary, fallback = self._select_models(tier, preferred_provider)
        cost_est = primary.cost_per_1k_tokens * 0.5  # for 500 output tokens

        return RoutingDecision(
            tier=tier,
            primary=primary,
            fallback_chain=fallback,
            complexity_score=complexity_score,
            reason=reason,
            estimated_cost_usd=round(cost_est, 6),
        )

    def route_for_plan(
        self,
        raw_input: str,
        plan_code: str,
        mode: str = "auto",
        force_tier: Optional[str] = None,
    ) -> RoutingDecision:
        """
        Plan-aware routing: applies ModelConstraints from plan_config
        then delegates to the standard route() method.

        FREE:    always routes to cheap (BYOK-only in the public plan)
        STARTER: cheap + mid, no managed high-tier route
        PRO:     cheap + mid; limited high-tier probability for complex work
        TEAM:    full access
        """
        from services.plan_config import get_model_constraints, normalize_plan
        plan = normalize_plan(plan_code)
        constraints = get_model_constraints(plan)

        # If caller supplied force_tier, honour it only if plan allows it
        if force_tier and force_tier not in constraints.allowed_tiers:
            force_tier = constraints.max_tier

        # No force_tier -> classify complexity then cap by plan
        if not force_tier:
            score = self._classify(raw_input, mode)
            natural_tier = self._score_to_tier(score)

            if natural_tier not in constraints.allowed_tiers:
                # Complexity suggests high but plan doesn't allow it
                if natural_tier == "high" and "mid" in constraints.allowed_tiers:
                    # Small probability: allow high for complex PRO queries
                    if random.random() < constraints.high_tier_probability:
                        force_tier = "high"
                    else:
                        force_tier = "mid"
                else:
                    force_tier = constraints.max_tier

        return self.route(
            raw_input=raw_input,
            mode=mode,
            force_tier=force_tier,
            preferred_provider=constraints.preferred_provider,
        )

    def route_with_economics(self, raw_input: str, mode: str, ctx, cache_hit_likely: bool = False):
        """
        Margin-aware model routing layered on top of ModelRouter.
        """
        from services.routing_economics import get_routing_economics
        return get_routing_economics().route_with_economics(raw_input, mode, ctx, cache_hit_likely)

    def classify_complexity(self, text: str, mode: str = "auto") -> float:
        """Public accessor for complexity score (0.0–1.0)."""
        return self._classify(text, mode)

    # ── Private ────────────────────────────────────────────────

    def _classify(self, text: str, mode: str) -> float:
        """
        Returns complexity score 0.0 (trivial) -> 1.0 (expert).
        Pure heuristics -- O(n) string ops, <1ms.
        """
        if not text:
            return 0.1

        words = text.split()
        word_count = len(words)

        # Word count signal (0–0.3)
        wc_score = min(0.30, word_count / 300)

        # Technical vocabulary density (0–0.4)
        complex_hits = len(_COMPLEX_SIGNALS.findall(text))
        medium_hits = len(_MEDIUM_SIGNALS.findall(text))
        vocab_score = min(0.40, (complex_hits * 0.12 + medium_hits * 0.04))

        # Question/instruction count (multiple sub-tasks -> more complex)
        sub_tasks = len(re.findall(r"[.?!]\s+(?=[A-Z])", text))
        task_score = min(0.15, sub_tasks * 0.03)

        # Structural signals: numbered lists, code blocks, comparisons
        struct_score = 0.0
        if re.search(r"```|`\w", text):
            struct_score += 0.08
        if re.search(r"\bvs\b|\bcompare\b|\bcontrast\b", text, re.I):
            struct_score += 0.05
        if re.search(r"\d+\.\s+\w", text):
            struct_score += 0.04
        struct_score = min(0.15, struct_score)

        score = wc_score + vocab_score + task_score + struct_score

        # Mode bump
        if mode == "architect":
            score = min(1.0, score + 0.30)
        elif mode == "pro":
            score = min(1.0, score + 0.15)
        elif mode == "fast":
            score = max(0.0, score - 0.20)

        return round(min(1.0, max(0.0, score)), 3)

    def _score_to_tier(self, score: float) -> str:
        if score < self.force_cheap_below:
            return "cheap"
        if score > self.force_high_above:
            return "high"
        return "mid"

    def _select_models(
        self, tier: str, preferred_provider: Optional[str]
    ) -> tuple[ModelSpec, list[ModelSpec]]:
        tier_map = {"cheap": CHEAP_MODELS, "mid": MID_MODELS, "high": HIGH_MODELS}
        candidates = tier_map.get(tier, MID_MODELS)

        # Prefer requested provider if available in tier
        primary = candidates[0]
        if preferred_provider:
            for m in candidates:
                if m.provider == preferred_provider.lower():
                    primary = m
                    break

        # Fallback: same tier -> tier up
        fallback: list[ModelSpec] = [m for m in candidates if m != primary]
        if tier == "cheap":
            fallback += MID_MODELS[:1]
        elif tier == "mid":
            fallback += HIGH_MODELS[:1]
        # high tier: no upward fallback, add mid as cost-reduction fallback
        if tier == "high":
            fallback += MID_MODELS[:1]

        return primary, fallback

    def _reason(self, text: str, mode: str, score: float, tier: str) -> str:
        parts = [f"complexity={score:.2f}", f"mode={mode}", f"tier={tier}"]
        if _COMPLEX_SIGNALS.search(text):
            parts.append("technical_vocab_detected")
        return " | ".join(parts)


# ── Singleton ──────────────────────────────────────────────────
_router: Optional[ModelRouter] = None


def get_model_router() -> ModelRouter:
    global _router
    if _router is None:
        _router = ModelRouter(
            force_cheap_below_score=float(os.getenv("ROUTER_CHEAP_THRESHOLD", "0.25")),
            force_high_above_score=float(os.getenv("ROUTER_HIGH_THRESHOLD", "0.70")),
        )
    return _router
