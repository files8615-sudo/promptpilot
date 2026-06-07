from __future__ import annotations

import json
import re
from typing import Optional

from prompt_intelligence_engine.app.core.config import AppConfig
from prompt_intelligence_engine.app.core.logging import get_logger
from prompt_intelligence_engine.app.domain.models import IntentResult, IntentType, PromptRequest
from prompt_intelligence_engine.app.infrastructure.llm.factory import ProviderFactory


logger = get_logger("intent_compiler")


class IntentCompiler:
    """Compile intent using LLM-first approach with heuristic fallback."""

    def __init__(self, config: AppConfig, provider_factory: ProviderFactory) -> None:
        self._config = config
        self._provider_factory = provider_factory
        # Fallback heuristic rules
        self._heuristic_rules: tuple[tuple[IntentType, tuple[str, ...]], ...] = (
            (IntentType.DEBUG, ("error", "traceback", "exception", "bug", "fail")),
            (IntentType.REFACTOR, ("refactor", "simplify", "clean up", "optimize code")),
            (IntentType.GENERATE, ("generate", "create", "build", "write")),
            (IntentType.SUMMARIZE, ("summarize", "summary", "condense")),
            (IntentType.PLAN, ("plan", "roadmap", "steps", "strategy")),
            (IntentType.COMPARE, ("compare", "difference", "trade-off")),
            (IntentType.ANALYZE, ("analyze", "review", "inspect", "evaluate")),
        )

    async def compile(self, request: PromptRequest) -> IntentResult:
        """Attempt LLM parsing; fall back to heuristics on failure."""
        try:
            return await self._compile_llm(request)
        except Exception as exc:
            logger.warning("intent_compiler.llm_failed", error=str(exc))
            return self._compile_heuristic(request)

    async def analyze(self, request: PromptRequest) -> IntentResult:
        """Backward-compatible alias for compile()."""
        return await self.compile(request)

    async def _compile_llm(self, request: PromptRequest) -> IntentResult:
        """Use LLM to parse intent with structured extraction."""
        provider = self._provider_factory.get_judge_provider()
        model = self._provider_factory.judge_model_name

        from prompt_intelligence_engine.app.domain.models import ChatMessage

        system_prompt = """You are an intent classifier. Analyze the user's request and return a JSON object with:
{
  "intent": one of ["debug", "refactor", "generate", "summarize", "plan", "compare", "analyze"],
  "confidence": float 0.0-1.0,
  "task_type": brief string like "multi_step", "single_step", "exploratory",
  "complexity": "low" | "medium" | "high",
  "risk_level": "low" | "medium" | "high",
  "summary": brief description
}"""

        messages = [
            ChatMessage(role="system", content=system_prompt),
            ChatMessage(role="user", content=request.prompt),
        ]

        response = await provider.generate(
            messages,
            model=model,
            temperature=0.2,
            timeout_seconds=self._config.llm_timeout_seconds,
        )

        # Extract JSON from response
        parsed = self._extract_json(response.content)
        if not parsed:
            raise ValueError("Could not extract JSON from LLM response")

        intent_str = parsed.get("intent", "unknown").lower()
        try:
            intent = IntentType(intent_str)
        except ValueError:
            intent = IntentType.UNKNOWN

        confidence = float(parsed.get("confidence", 0.55))
        task_type = parsed.get("task_type", "single_step")
        complexity = parsed.get("complexity", "medium")
        risk_level = parsed.get("risk_level", "low")
        summary = parsed.get("summary", f"Classified as {intent.value}")

        constraints = ["Preserve user intent precisely.", "Avoid adding unsupported assumptions."]
        if risk_level == "high":
            constraints.append("Require explicit confirmation before destructive actions.")

        tags = [request.mode.value, risk_level, intent.value, task_type, complexity]

        return IntentResult(
            intent=intent,
            confidence=confidence,
            summary=summary,
            risk_level=risk_level,
            constraints=constraints,
            tags=tags,
        )

    def _compile_heuristic(self, request: PromptRequest) -> IntentResult:
        """Fallback heuristic-based intent classification."""
        prompt = request.prompt.lower()
        intent = IntentType.UNKNOWN
        confidence = 0.55

        for candidate, tokens in self._heuristic_rules:
            if any(token in prompt for token in tokens):
                intent = candidate
                confidence = 0.86
                break

        if len(prompt) > 1200:
            confidence = min(0.96, confidence + 0.08)

        task_type = "multi_step" if any(word in prompt for word in ["and then", "after", "once", "finally", "steps"]) else "single_step"
        complexity = "low"
        if len(prompt) > 500:
            complexity = "high" if len(prompt) > 1000 else "medium"

        risk_level = "low"
        if re.search(r"\b(delete|drop table|override|secret|token|password)\b", prompt):
            risk_level = "high"
        elif re.search(r"\b(pay|billing|prod|production|customer)\b", prompt):
            risk_level = "medium"

        constraints = ["Preserve user intent precisely.", "Avoid adding unsupported assumptions."]
        if risk_level == "high":
            constraints.append("Require explicit confirmation before destructive actions.")

        tags = [request.mode.value, risk_level, intent.value, task_type, complexity]

        return IntentResult(
            intent=intent,
            confidence=confidence,
            summary=f"Classified as {intent.value} ({task_type}, {complexity}) with {risk_level} risk.",
            risk_level=risk_level,
            constraints=constraints,
            tags=tags,
        )

    def _extract_json(self, text: str) -> Optional[dict]:
        """Extract first JSON object from text."""
        try:
            # Try to find JSON block
            match = re.search(r"\{.*\}", text, re.DOTALL)
            if match:
                return json.loads(match.group(0))
        except Exception:
            pass
        return None
