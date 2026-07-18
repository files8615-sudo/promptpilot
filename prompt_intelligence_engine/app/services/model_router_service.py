"""
prompt_intelligence_engine/app/services/model_router_service.py
────────────────────────────────────────────────────────────────
Model Router Service — maps task complexity to the cheapest capable model.

Python backend equivalent of TypeScript ModelRouter.ts.
Called from the pipeline API to provide server-side model recommendations
that can override client-side suggestions based on org policy.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ModelKey = Literal[
    "groq-llama-3-8b", "groq-llama-3", "gemini-flash",
    "claude-haiku", "claude-sonnet", "gpt-4o-mini", "gpt-4o",
]

INTENT_COMPLEXITY: dict[str, float] = {
    "BUG_FIX": 0.35, "FEATURE": 0.55, "REFACTOR": 0.50,
    "DOCUMENTATION": 0.25, "TESTING": 0.40, "SECURITY": 0.70,
    "PERFORMANCE": 0.60, "ARCHITECTURE": 0.80, "DEVOPS": 0.45,
    "UNKNOWN": 0.40,
}

# Ordered cheapest → most capable
MODEL_TIERS: list[dict] = [
    {"model": "groq-llama-3-8b", "display": "Groq Llama 3.1 8B",   "max_complexity": 0.20, "quality": 60},
    {"model": "gemini-flash",    "display": "Gemini 2.0 Flash",     "max_complexity": 0.35, "quality": 72},
    {"model": "gpt-4o-mini",     "display": "GPT-4o Mini",          "max_complexity": 0.50, "quality": 78},
    {"model": "claude-haiku",    "display": "Claude Haiku 3.5",     "max_complexity": 0.55, "quality": 80},
    {"model": "groq-llama-3",    "display": "Groq Llama 3.3 70B",   "max_complexity": 0.65, "quality": 82},
    {"model": "gpt-4o",          "display": "GPT-4o",               "max_complexity": 0.85, "quality": 92},
    {"model": "claude-sonnet",   "display": "Claude Sonnet 4.5",    "max_complexity": 1.00, "quality": 96},
]


@dataclass
class ModelRecommendation:
    recommended: str
    display_name: str
    complexity_score: float
    reasoning: str
    alternatives: list[str]
    estimated_quality: int


class ModelRouterService:
    def recommend(
        self,
        intent_type: str,
        context_tokens: int,
        entity_count: int = 0,
        urgency: str = "MEDIUM",
        constraint_count: int = 0,
        user_preference: str | None = None,
    ) -> ModelRecommendation:
        complexity = self._score_complexity(
            intent_type, context_tokens, entity_count, urgency, constraint_count
        )

        selected = MODEL_TIERS[-1]
        for tier in MODEL_TIERS:
            if complexity <= tier["max_complexity"]:
                selected = tier
                break

        # Respect user preference if capable
        if user_preference:
            for tier in MODEL_TIERS:
                if tier["model"] == user_preference and tier["max_complexity"] >= complexity:
                    selected = tier
                    break

        alternatives = [
            t["model"] for t in MODEL_TIERS
            if t["model"] != selected["model"] and t["max_complexity"] >= complexity
        ][:2]

        reasoning = self._reasoning(intent_type, complexity, selected["display"], entity_count, urgency)

        return ModelRecommendation(
            recommended=selected["model"],
            display_name=selected["display"],
            complexity_score=round(complexity, 2),
            reasoning=reasoning,
            alternatives=alternatives,
            estimated_quality=selected["quality"],
        )

    def _score_complexity(
        self,
        intent_type: str,
        context_tokens: int,
        entity_count: int,
        urgency: str,
        constraint_count: int,
    ) -> float:
        base = INTENT_COMPLEXITY.get(intent_type, 0.40)
        if context_tokens > 6000: base += 0.10
        elif context_tokens > 3000: base += 0.05
        base += min(entity_count * 0.02, 0.08)
        if urgency == "HIGH": base += 0.05
        base += min(constraint_count * 0.02, 0.06)
        return min(round(base, 2), 1.0)

    def _reasoning(self, intent_type: str, complexity: float, model_name: str, entity_count: int, urgency: str) -> str:
        parts = [f"Complexity score: {int(complexity * 100)}%"]
        if intent_type == "SECURITY":   parts.append("Security tasks require nuanced reasoning")
        if intent_type == "ARCHITECTURE": parts.append("Architecture tasks need deep reasoning")
        if entity_count > 3:            parts.append(f"{entity_count} entities involved")
        if urgency == "HIGH":           parts.append("High urgency flagged")
        return f"{model_name} recommended — {', '.join(parts)}."
