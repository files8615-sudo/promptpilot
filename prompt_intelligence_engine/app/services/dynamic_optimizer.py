from __future__ import annotations

import math
from typing import Tuple

from prompt_intelligence_engine.app.core.config import AppConfig
from prompt_intelligence_engine.app.domain.models import PromptBundle, PromptRequest
from services.cost_service import get_cost_service
from prompt_intelligence_engine.app.core.logging import get_logger
from metrics import increment_dynamic_optimization


logger = get_logger("dynamic_optimizer")
from database.models import AsyncSessionLocal, OptimizationAudit, utcnow
import json


class DynamicOptimizer:
    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._cost = get_cost_service()
        # fraction of budget usage at which to trigger optimization
        self._threshold = float(
            0.8
        )
        # when compressing, target tokens to keep
        self._compress_target_tokens = int(512)
        self._min_iterations = 1

    async def assess(self, request: PromptRequest, bundle: PromptBundle) -> dict:
        """Return actions dict. Possible keys:
           - max_iterations: int
           - downgrade_to: Optional[str]
           - compress_to_tokens: Optional[int]
        """
        try:
            usage = await self._cost.get_monthly_usage(request.tenant_id)
            budget = await self._cost.get_budget(request.tenant_id)
        except Exception:
            return {}

        if budget <= 0:
            return {}

        ratio = usage / float(budget)
        if ratio < self._threshold:
            return {}

        # When near budget threshold: propose optimizations
        actions: dict = {}
        # reduce iterations to minimal allowed
        actions["max_iterations"] = self._min_iterations
        # propose model downgrade if enforce_budget suggests it
        # estimate tokens roughly from message lengths
        est_tokens = self._estimate_tokens(bundle)
        est_cost = self._cost.estimate_cost(bundle.model, est_tokens)
        decision = await self._cost.enforce_budget(request.tenant_id, request.user_id, est_cost)
        if not decision.get("allowed", True):
            if decision.get("action") == "downgrade":
                actions["downgrade_to"] = decision.get("downgrade_to")
        # suggest compress target tokens
        actions["compress_to_tokens"] = self._compress_target_tokens
        # Audit log and metric
        try:
            logger.info("dynamic_optimization.triggered", tenant_id=request.tenant_id, request_id=request.request_id, usage=usage, budget=budget, ratio=ratio, actions=actions)
            # increment metric for each action type
            act = actions.get("downgrade_to") and "downgrade" or "compress"
            increment_dynamic_optimization(request.tenant_id, request.request_id, act)
            # persist audit record asynchronously (fire-and-forget)
            try:
                # store minimal details
                details = {"actions": actions, "usage": usage, "budget": budget, "ratio": ratio}

                async def _persist():
                    async with AsyncSessionLocal() as session:
                        rec = OptimizationAudit(
                            request_id=request.request_id,
                            tenant_id=request.tenant_id,
                            user_id=request.user_id,
                            action=act,
                            details=details,
                            created_at=utcnow(),
                        )
                        session.add(rec)
                        try:
                            await session.commit()
                        except Exception:
                            await session.rollback()

                # schedule background task without awaiting to avoid blocking assessment
                import asyncio

                asyncio.create_task(_persist())
            except Exception:
                logger.exception("Failed to schedule optimization audit persistence")
        except Exception:
            logger.exception("Failed to emit dynamic optimization audit/metric")

        return actions

    def _estimate_tokens(self, bundle: PromptBundle) -> int:
        # rough heuristic: 4 chars per token
        total_chars = sum(len(m.content) for m in bundle.messages)
        return max(1, math.ceil(total_chars / 4))

    def compress_messages(self, messages, max_tokens: int):
        """Compress messages to fit within max_tokens by truncating content."""
        if max_tokens <= 0:
            return []

        # allocate tokens evenly by message but preserve order; estimate 4 chars per token
        max_chars = max_tokens * 4
        total_chars = sum(len(m.content) for m in messages)
        if total_chars <= max_chars:
            return messages

        # drop older messages first (keep most recent)
        result = []
        remaining = max_chars
        for m in reversed(messages):
            c = m.content
            if len(c) <= remaining:
                # keep whole
                result.append(m)
                remaining -= len(c)
            else:
                # keep truncated tail of message to preserve recency
                take = max(0, remaining)
                if take > 0:
                    truncated = c[-take:]
                    nm = m.model_copy(update={"content": truncated})
                    result.append(nm)
                    remaining = 0
                break

        # restore original order
        return list(reversed(result))
