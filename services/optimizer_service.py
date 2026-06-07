from __future__ import annotations

import os

from domain.models import PromptRequest
from main import PromptOptimizer
from services.memoization import TTLMemo, stable_hash


class OptimizerService:
    def __init__(self):
        self.optimizer = PromptOptimizer()
        self.memo = TTLMemo(ttl_seconds=300.0, max_items=2000)

    def resolve_iterations(self, request: PromptRequest, load_tier: str, complexity_level: str) -> int:
        size = len((request.raw_prompt or "").strip())

        base_by_complexity = {
            "basic": 1,
            "intermediate": 2,
            "advanced": 3,
            "expert": 4,
        }
        base = base_by_complexity.get((complexity_level or "basic").lower(), 2)

        if size > 4000:
            base = max(1, base - 2)
        elif size > 1500:
            base = max(1, base - 1)

        if load_tier == "overloaded":
            base = max(1 if complexity_level in {"advanced", "expert"} else 0, base - 2)
        elif load_tier == "degraded":
            base = max(1 if complexity_level in {"advanced", "expert"} else 0, base - 1)

        hard_cap = int(os.getenv("OPTIMIZER_MAX_ITERS", "4"))
        return max(0, min(base, hard_cap))

    async def optimize(self, request: PromptRequest, iterations: int):
        key = stable_hash({"service": "optimize", "request": request.__dict__, "iterations": iterations})
        cached = self.memo.get(key)
        if cached is not None:
            return cached
        result = await self.optimizer.optimize_prompt(request, target_iterations=iterations)
        self.memo.set(key, result)
        return result
