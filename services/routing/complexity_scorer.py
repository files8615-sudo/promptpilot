"""
Request Complexity Scorer — Pre-routing analytics classifier.
Predicts workload complexity to guide optimal, cost-efficient model selection.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Dict, Optional

logger = logging.getLogger(__name__)

# Code constructs regex patterns
CODE_PATTERNS = [
    r"def\s+[a-zA-Z_]\w*\s*\(",
    r"class\s+[a-zA-Z_]\w*",
    r"import\s+[a-zA-Z_]",
    r"from\s+[a-zA-Z_]\w*\s+import",
    r"const\s+\w+\s*=",
    r"function\s+[a-zA-Z_]\w*\s*\(",
    r"fn\s+[a-zA-Z_]\w*\s*\(",
    r"SELECT\s+.*\s+FROM",
    r"<html>",
    r"\{\s*\"[^\"]+\"\s*:\s*",
    r"```[a-zA-Z]*"
]

# Reasoning intent keywords
REASONING_KEYWORDS = [
    "prove", "verify", "solve", "math", "calculus", "explain logically",
    "step-by-step", "derivation", "theorem", "deduce", "algorithm",
    "architecture design", "optimization", "optimize", "analyze",
    "complexity", "formal methods", "invariant"
]

# High volume / long output keywords
OUTPUT_EXP_KEYWORDS = [
    "write a long", "comprehensive report", "full article", "detailed guide",
    "exhaustive list", "step-by-step explanation", "in-depth breakdown",
    "translate the entire"
]

@dataclass(frozen=True)
class ComplexityScore:
    score: float  # Normalized 0.0 to 1.0
    dimension_scores: Dict[str, float]
    recommended_tier: str
    recommended_model: str
    routing_reason: str

class ComplexityScorer:
    """
    Analyses prompt structures and metadata before provider routing to match
    workload complexity with the most cost-effective provider layer.
    """
    def __init__(self) -> None:
        self._compiled_code_regex = [re.compile(p, re.IGNORECASE) for p in CODE_PATTERNS]

    def classify(
        self,
        raw_input: str,
        mode: str = "auto",
        estimated_input_tokens: Optional[int] = None,
        workspace_size: int = 0,
        retry_count: int = 0,
        cache_probability: float = 0.0,
    ) -> ComplexityScore:
        prompt = raw_input or ""
        prompt_len = len(prompt)

        # 1. Prompt Length Signal (normalized over 10k chars)
        len_score = min(1.0, prompt_len / 10000.0)

        # 2. Code Density Signal
        code_matches = sum(1 for regex in self._compiled_code_regex if regex.search(prompt))
        code_score = min(1.0, code_matches / 4.0)

        # 3. Reasoning Depth Signal
        reasoning_matches = sum(1 for kw in REASONING_KEYWORDS if kw in prompt.lower())
        reasoning_score = min(1.0, reasoning_matches / 3.0)

        # 4. Output Inflation Risk Signal
        output_matches = sum(1 for kw in OUTPUT_EXP_KEYWORDS if kw in prompt.lower())
        output_score = min(1.0, output_matches / 2.0)

        # 5. Retry / Workload Instability Signal
        retry_score = min(1.0, retry_count / 3.0)

        # 6. Workspace Size Signal (normalized over 100k chars / context)
        context_score = min(1.0, workspace_size / 100000.0)

        # Weighted calculation of overall complexity score
        weights = {
            "length": 0.15,
            "code": 0.25,
            "reasoning": 0.25,
            "output": 0.15,
            "retry": 0.10,
            "context": 0.10
        }

        score = (
            len_score * weights["length"] +
            code_score * weights["code"] +
            reasoning_score * weights["reasoning"] +
            output_score * weights["output"] +
            retry_score * weights["retry"] +
            context_score * weights["context"]
        )

        # Adjust score for cache-likelihood candidate (cheap routing)
        if cache_probability >= 0.70:
            score = max(0.0, score - 0.3)

        # Mode overrides
        if mode == "fast":
            recommended_tier = "cheap"
            recommended_model = "llama-3.1-8b-instant"
        elif mode == "architect":
            recommended_tier = "high"
            recommended_model = "gpt-4o"
        else:
            # Map complexity score to tier and model
            if score < 0.25:
                if code_score > 0.1:
                    recommended_tier = "mid"
                    recommended_model = "gpt-4o-mini"
                else:
                    recommended_tier = "cheap"
                    recommended_model = "llama-3.1-8b-instant"
            elif score < 0.55:
                # Is it mostly code or general task?
                if code_score > 0.4:
                    recommended_tier = "mid"
                    recommended_model = "gpt-4o-mini"
                else:
                    recommended_tier = "mid"
                    recommended_model = "gemini-1.5-flash"
            else:
                recommended_tier = "high"
                recommended_model = "gpt-4o" if code_score > 0.5 else "claude-3-5-sonnet-20241022"

        dimensions = {
            "prompt_length": round(len_score, 3),
            "code_density": round(code_score, 3),
            "reasoning_depth": round(reasoning_score, 3),
            "output_expectation": round(output_score, 3),
            "retry_instability": round(retry_score, 3),
            "context_pressure": round(context_score, 3)
        }

        reasons = []
        if code_score > 0.4: reasons.append("high_code_density")
        if reasoning_score > 0.5: reasons.append("deep_reasoning")
        if retry_count > 0: reasons.append(f"retries={retry_count}")
        if prompt_len > 5000: reasons.append("large_prompt")
        reason_str = ", ".join(reasons) if reasons else "default_classification"

        return ComplexityScore(
            score=round(score, 4),
            dimension_scores=dimensions,
            recommended_tier=recommended_tier,
            recommended_model=recommended_model,
            routing_reason=f"complexity_score={score:.2f} [{reason_str}]"
        )

_scorer_instance: Optional[ComplexityScorer] = None

def get_complexity_scorer() -> ComplexityScorer:
    global _scorer_instance
    if _scorer_instance is None:
        _scorer_instance = ComplexityScorer()
    return _scorer_instance
