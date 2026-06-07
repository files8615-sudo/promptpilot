from __future__ import annotations

import asyncio
from typing import Callable, Any
from dataclasses import dataclass

from prompt_intelligence_engine.app.core.config import AppConfig
from prompt_intelligence_engine.app.domain.models import PromptBundle, PromptRequest
from prompt_intelligence_engine.app.services.evaluator import EvaluatorService
from prompt_intelligence_engine.app.services.prompt_refiner import PromptRefiner
from services.cost_service import get_cost_service
from prompt_intelligence_engine.app.core.logging import get_logger


logger = get_logger("iterative_optimizer")


@dataclass
class IterationRecord:
    iteration: int
    score: float
    issues: list
    improvements: list
    tokens: int
    cost_usd: float


class IterativePromptOptimizer:
    """Run iterative prompt optimization asynchronously.

    execute_fn(bundle) -> ExecutionArtifact (awaitable)
    """

    def __init__(self, config: AppConfig, evaluator: EvaluatorService, refiner: PromptRefiner) -> None:
        self._config = config
        self._evaluator = evaluator
        self._refiner = refiner
        self._cost = get_cost_service()
        self._max_iterations = 5

    async def optimize(self, request: PromptRequest, bundle: PromptBundle, execute_fn: Callable[[PromptBundle], Any], *, max_iterations: int | None = None, cost_limit_usd: float | None = None) -> dict:
        max_iters = min(self._max_iterations, max_iterations) if max_iterations else self._max_iterations
        threshold_pct = float(self._config.evaluation_threshold) * 100.0

        history: list[IterationRecord] = []
        total_cost = 0.0
        seen_prompts = set()

        current_bundle = bundle

        for i in range(1, max_iters + 1):
            logger.info("optimizer.iteration.start", iteration=i, request_id=request.request_id)

            # prevent infinite loop if prompt doesn't change
            if current_bundle.user_prompt in seen_prompts:
                logger.info("optimizer.stopping.unchanged_prompt", iteration=i, request_id=request.request_id)
                stopped_reason = "unchanged_prompt"
                break
            seen_prompts.add(current_bundle.user_prompt)

            # Execute LLM
            try:
                exec_art = await execute_fn(current_bundle)
            except Exception as exc:
                logger.exception("optimizer.execution.failed", exc=exc)
                stopped_reason = "execution_failure"
                break

            # tokens extraction
            tokens = 0
            try:
                tu = getattr(exec_art, "token_usage", None) or getattr(exec_art, "tokens", None) or 0
                if isinstance(tu, dict):
                    tokens = sum(int(v) for v in tu.values())
                else:
                    tokens = int(tu)
            except Exception:
                tokens = 0

            # cost estimation
            try:
                cost = getattr(exec_art, "estimated_cost_usd", None)
                if cost is None:
                    cost = self._cost.estimate_cost(current_bundle.model, tokens)
            except Exception:
                cost = 0.0

            total_cost += float(cost or 0.0)

            # cost-aware stopping
            if cost_limit_usd is not None and total_cost > float(cost_limit_usd):
                logger.info("optimizer.stopping.cost_limit", total_cost=total_cost, limit=cost_limit_usd, request_id=request.request_id)
                stopped_reason = "cost_limit"
                break

            # evaluate output
            evaluation = await self._evaluator.evaluate_output(request, current_bundle, exec_art)
            score = float(evaluation.get("score", 0.0))
            issues = evaluation.get("issues", [])
            improvements = evaluation.get("improvements", [])

            history.append(IterationRecord(iteration=i, score=score, issues=issues, improvements=improvements, tokens=tokens, cost_usd=cost))

            logger.info("optimizer.iteration.result", iteration=i, score=score, issues=issues, improvements=improvements, tokens=tokens, cost_usd=cost, request_id=request.request_id)

            # success condition
            if score >= threshold_pct:
                stopped_reason = "threshold_reached"
                break

            # prepare next prompt
            refined = await self._refiner.refine_prompt(current_bundle.user_prompt, improvements)
            # update bundle: replace user_prompt and update messages (keep system prompt intact)
            try:
                msgs = list(current_bundle.messages)
                # find last user message index
                last_user_idx = None
                for idx in range(len(msgs) - 1, -1, -1):
                    if msgs[idx].role.lower() == "user":
                        last_user_idx = idx
                        break
                if last_user_idx is not None:
                    msgs[last_user_idx] = msgs[last_user_idx].model_copy(update={"content": refined})
                else:
                    # append new user message
                    from prompt_intelligence_engine.app.domain.models import ChatMessage

                    msgs.append(ChatMessage(role="user", content=refined))

                current_bundle = current_bundle.model_copy(update={"user_prompt": refined, "messages": msgs})
            except Exception:
                logger.exception("optimizer.refinement_failed", iteration=i, request_id=request.request_id)
                stopped_reason = "refinement_failure"
                break

            # small delay to avoid tight loop
            await asyncio.sleep(0)

        else:
            # loop completed without break
            stopped_reason = "max_iterations_reached"
        # include last execution artifact if available
        last_exec = locals().get("exec_art", None)
        result = {
            "request_id": request.request_id,
            "final_bundle": current_bundle,
            "last_execution": last_exec,
            "history": [r.__dict__ for r in history],
            "total_cost_usd": total_cost,
            "stopped_reason": stopped_reason,
        }
        return result
