"""
prompt_intelligence_engine/app/services/cost_service.py
─────────────────────────────────────────────────────────
Cost Intelligence Service — computes before/after token costs with
provider-specific pricing and efficiency grading.

This is the Python backend equivalent of the TypeScript CostIntelligence.ts.
Used by the pipeline API endpoint to return authoritative cost estimates
that are displayed in the frontend dashboard.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

# ── Provider cost table (USD per 1K tokens) ──────────────────────────────────

PROVIDER_COSTS: dict[str, dict[str, float]] = {
    "groq-llama-3-8b": {"input": 0.00005,  "output": 0.00008,  "latency_per_k_token_ms": 1.5},
    "groq-llama-3":    {"input": 0.00059,  "output": 0.00079,  "latency_per_k_token_ms": 2.0},
    "gemini-flash":    {"input": 0.000075, "output": 0.0003,   "latency_per_k_token_ms": 1.8},
    "claude-haiku":    {"input": 0.00025,  "output": 0.00125,  "latency_per_k_token_ms": 2.5},
    "claude-sonnet":   {"input": 0.003,    "output": 0.015,    "latency_per_k_token_ms": 4.0},
    "gpt-4o-mini":     {"input": 0.00015,  "output": 0.0006,   "latency_per_k_token_ms": 2.2},
    "gpt-4o":          {"input": 0.005,    "output": 0.015,    "latency_per_k_token_ms": 5.0},
}

OUTPUT_MULTIPLIERS: dict[str, float] = {
    "BUG_FIX": 0.30, "FEATURE": 0.60, "REFACTOR": 0.50,
    "DOCUMENTATION": 0.40, "TESTING": 0.70, "SECURITY": 0.35,
    "PERFORMANCE": 0.40, "ARCHITECTURE": 0.45, "DEVOPS": 0.50,
    "UNKNOWN": 0.40,
}

Grade = Literal["A+", "A", "B", "C", "D"]


@dataclass
class TokenCostBreakdown:
    input_tokens: int
    output_tokens_estimate: int
    total_tokens: int
    cost_usd: float
    latency_estimate_ms: int


@dataclass
class SavingsResult:
    tokens_absolute: int
    token_percent: int
    cost_usd: float
    cost_percent: int
    latency_ms: int


@dataclass
class CostEstimate:
    original: TokenCostBreakdown
    optimized: TokenCostBreakdown
    savings: SavingsResult
    model: str
    quality_confidence: int
    grade: Grade
    confidence_interval: tuple[float, float]


class CostService:
    def estimate(
        self,
        total_repo_tokens: int,
        optimized_input_tokens: int,
        intent_type: str,
        model: str,
        quality_coverage: float = 0.85,
    ) -> CostEstimate:
        costs = PROVIDER_COSTS.get(model, PROVIDER_COSTS["gpt-4o"])
        output_mult = OUTPUT_MULTIPLIERS.get(intent_type, 0.40)

        # Original: naive baseline (all repo tokens)
        orig_input = total_repo_tokens
        orig_output = int(total_repo_tokens * output_mult)
        original = self._breakdown(orig_input, orig_output, costs)

        # Optimized
        opt_output = int(optimized_input_tokens * output_mult)
        optimized = self._breakdown(optimized_input_tokens, opt_output, costs)

        tokens_saved = max(0, original.total_tokens - optimized.total_tokens)
        cost_saved = max(0.0, original.cost_usd - optimized.cost_usd)
        latency_saved = max(0, original.latency_estimate_ms - optimized.latency_estimate_ms)

        token_pct = int((tokens_saved / original.total_tokens) * 100) if original.total_tokens > 0 else 0
        cost_pct = int((cost_saved / original.cost_usd) * 100) if original.cost_usd > 0 else 0

        quality_confidence = min(95, int(quality_coverage * 100))
        grade = self._grade(token_pct, quality_confidence)
        lo = max(0.0, (cost_pct - 15) / 100)
        hi = min(1.0, (cost_pct + 15) / 100)

        return CostEstimate(
            original=original,
            optimized=optimized,
            savings=SavingsResult(
                tokens_absolute=tokens_saved,
                token_percent=token_pct,
                cost_usd=round(cost_saved, 6),
                cost_percent=cost_pct,
                latency_ms=latency_saved,
            ),
            model=model,
            quality_confidence=quality_confidence,
            grade=grade,
            confidence_interval=(round(lo, 3), round(hi, 3)),
        )

    def estimate_tokens(self, text: str) -> int:
        """BPE approximation: ~3.8 chars per token for code."""
        return max(1, int(len(text) / 3.8))

    def _breakdown(self, input_tokens: int, output_tokens: int, costs: dict) -> TokenCostBreakdown:
        input_cost = (input_tokens / 1000) * costs["input"]
        output_cost = (output_tokens / 1000) * costs["output"]
        latency = int((input_tokens + output_tokens) * costs["latency_per_k_token_ms"] / 1000)
        return TokenCostBreakdown(
            input_tokens=input_tokens,
            output_tokens_estimate=output_tokens,
            total_tokens=input_tokens + output_tokens,
            cost_usd=round(input_cost + output_cost, 6),
            latency_estimate_ms=latency,
        )

    def _grade(self, token_pct: int, quality: int) -> Grade:
        composite = token_pct * 0.6 + quality * 0.4
        if composite >= 88: return "A+"
        if composite >= 75: return "A"
        if composite >= 60: return "B"
        if composite >= 45: return "C"
        return "D"
