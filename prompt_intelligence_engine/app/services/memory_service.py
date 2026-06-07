from __future__ import annotations

from prompt_intelligence_engine.app.core.config import AppConfig
from prompt_intelligence_engine.app.domain.models import MemoryEntry, PipelineResult, ContextScope
from prompt_intelligence_engine.app.infrastructure.db.repositories import MemoryRepository, PromptRunRepository


class MemoryService:
    def __init__(self, config: AppConfig, memory_repository: MemoryRepository, run_repository: PromptRunRepository) -> None:
        self._config = config
        self._memory_repository = memory_repository
        self._run_repository = run_repository

    async def persist(self, request_tenant_id: str, request_user_id: str, result: PipelineResult, input_prompt: str) -> bool:
        await self._run_repository.create(result, request_tenant_id, request_user_id, input_prompt)

        memory_candidates = result.execution.raw_output[:1200]
        entries = [
            MemoryEntry(
                key=f"prompt:{result.request_id}",
                value={
                    "optimized_prompt": result.optimization.optimized_prompt,
                    "score": result.evaluation.score,
                    "provider": result.execution.provider.value,
                    "model": result.execution.model,
                },
                tags=["optimized_prompt", result.intent.intent.value, result.intent.risk_level],
                scope=ContextScope.MEMORY,
            ),
            MemoryEntry(
                key=f"lessons:{result.request_id}",
                value={"summary": result.intent.summary, "reasons": result.evaluation.reasons, "raw_excerpt": memory_candidates},
                tags=["evaluation", result.intent.intent.value],
                scope=ContextScope.MEMORY,
            ),
        ]

        for entry in entries:
            await self._memory_repository.upsert(entry, request_tenant_id)

        return True