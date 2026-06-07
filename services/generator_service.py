from __future__ import annotations

from dataclasses import asdict

from domain.models import PromptAnalysis, PromptRequest
from services.composer import PromptComposer
from services.memoization import TTLMemo, stable_hash


class GeneratorService:
    def __init__(self, memo_ttl_seconds: float = 180.0):
        self.composer = PromptComposer()
        self.memo = TTLMemo(ttl_seconds=memo_ttl_seconds, max_items=4000)

    def generate(self, request: PromptRequest, analysis: PromptAnalysis) -> str:
        key = stable_hash({
            "service": "generate",
            "request": asdict(request),
            "analysis": asdict(analysis),
        })
        cached = self.memo.get(key)
        if cached is not None:
            return cached
        prompt = self.composer.compose_best_prompt(request, analysis)
        self.memo.set(key, prompt)
        return prompt

    def variants(self, best_prompt: str, request: PromptRequest, analysis: PromptAnalysis):
        return self.composer.compose_variants(best_prompt, request, analysis)

    def simplify_for_overload(self, prompt: str) -> str:
        """Lightweight simplification for overloaded tier without additional model calls."""
        if not prompt:
            return prompt
        lines = [line.strip() for line in prompt.splitlines() if line.strip()]
        simplified = "\n".join(lines)
        # Keep size bounded under overload to protect downstream token usage.
        return simplified[:6000]
