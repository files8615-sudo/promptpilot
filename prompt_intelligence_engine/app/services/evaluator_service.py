from __future__ import annotations

import json
from collections.abc import Sequence

from prompt_intelligence_engine.app.core.config import AppConfig
from prompt_intelligence_engine.app.domain.models import ChatMessage, ContextItem, EvaluationResult, ExecutionArtifact, IntentResult, ProviderName, TaskGraph
from prompt_intelligence_engine.app.infrastructure.llm.base import LLMProvider


class EvaluatorService:
    def __init__(self, config: AppConfig, provider_factory) -> None:
        self._config = config
        self._provider_factory = provider_factory

    async def evaluate(
        self,
        intent: IntentResult,
        task_graph: TaskGraph,
        context: Sequence[ContextItem],
        execution: ExecutionArtifact,
    ) -> EvaluationResult:
        heuristic = self._heuristic_score(intent, task_graph, context, execution.raw_output)
        judge_provider = self._provider_factory.get_judge_provider()

        judge_prompt = [
            ChatMessage(
                role="system",
                content=(
                    "You evaluate prompt-engine outputs. Return JSON only with keys score, reasons, rubric, passed. "
                    "Score is 0.0 to 1.0."
                ),
            ),
            ChatMessage(
                role="user",
                content=json.dumps(
                    {
                        "intent": intent.model_dump(mode="json"),
                        "task_graph": task_graph.model_dump(mode="json"),
                        "context_count": len(context),
                        "execution_output": execution.raw_output,
                        "heuristic_score": heuristic,
                    },
                    ensure_ascii=False,
                ),
            ),
        ]

        try:
            response = await judge_provider.generate(
                judge_prompt,
                model=self._provider_factory.judge_model_name,
                temperature=0.0,
                timeout_seconds=self._config.llm_timeout_seconds,
            )
            parsed = json.loads(response.content)
            score = float(parsed.get("score", heuristic))
            reasons = list(parsed.get("reasons", []))
            rubric = {str(key): float(value) for key, value in dict(parsed.get("rubric", {})).items()}
            passed = bool(parsed.get("passed", score >= self._config.evaluation_threshold))
            return EvaluationResult(score=min(1.0, max(0.0, score)), reasons=reasons, rubric=rubric, passed=passed)
        except Exception:
            return EvaluationResult(score=heuristic, reasons=["Fell back to heuristic evaluation."], rubric={"heuristic": heuristic}, passed=heuristic >= self._config.evaluation_threshold)

    def _heuristic_score(
        self,
        intent: IntentResult,
        task_graph: TaskGraph,
        context: Sequence[ContextItem],
        output_text: str,
    ) -> float:
        score = 0.35
        if output_text.strip():
            score += 0.2
        if "optimized_prompt" in output_text:
            score += 0.2
        if len(output_text) > 120:
            score += 0.05
        if intent.risk_level == "high" and "safety" in output_text.lower():
            score += 0.05
        if len(task_graph.nodes) >= 5:
            score += 0.05
        if len(context) >= 3:
            score += 0.05
        return min(1.0, score)