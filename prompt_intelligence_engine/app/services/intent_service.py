from __future__ import annotations

import re

from prompt_intelligence_engine.app.domain.models import IntentResult, IntentType, PromptRequest


class IntentService:
    _task_rules: tuple[tuple[IntentType, tuple[str, ...]], ...] = (
        (IntentType.DEBUG, ("error", "traceback", "exception", "bug", "fail")),
        (IntentType.REFACTOR, ("refactor", "simplify", "clean up", "optimize code")),
        (IntentType.GENERATE, ("generate", "create", "build", "write")),
        (IntentType.SUMMARIZE, ("summarize", "summary", "condense")),
        (IntentType.PLAN, ("plan", "roadmap", "steps", "strategy")),
        (IntentType.COMPARE, ("compare", "difference", "trade-off")),
        (IntentType.ANALYZE, ("analyze", "review", "inspect", "evaluate")),
    )

    async def analyze(self, request: PromptRequest) -> IntentResult:
        prompt = request.prompt.lower()
        intent = IntentType.UNKNOWN
        confidence = 0.55

        for candidate, tokens in self._task_rules:
            if any(token in prompt for token in tokens):
                intent = candidate
                confidence = 0.86
                break

        if len(prompt) > 1200:
            confidence = min(0.96, confidence + 0.08)

        risk_level = "low"
        if re.search(r"\b(delete|drop table|override|secret|token|password)\b", prompt):
            risk_level = "high"
        elif re.search(r"\b(pay|billing|prod|production|customer)\b", prompt):
            risk_level = "medium"

        constraints = [
            "Preserve user intent precisely.",
            "Avoid adding unsupported assumptions.",
        ]
        if risk_level == "high":
            constraints.append("Require explicit confirmation before destructive actions.")

        tags = [request.mode.value, risk_level, intent.value]
        return IntentResult(
            intent=intent,
            confidence=confidence,
            summary=f"Classified request as {intent.value} with {risk_level} risk.",
            risk_level=risk_level,
            constraints=constraints,
            tags=tags,
        )