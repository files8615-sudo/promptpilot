from __future__ import annotations

import hashlib
import json
from typing import Any

from prompt_intelligence_engine.app.core.config import AppConfig
from prompt_intelligence_engine.app.domain.models import ContextItem, ContextScope, IntentResult, PromptRequest, ResolvedContext, TaskGraph
from prompt_intelligence_engine.app.infrastructure.cache.redis_client import RedisClient
from prompt_intelligence_engine.app.infrastructure.db.repositories import MemoryRepository


class ContextService:
    def __init__(self, config: AppConfig, cache: RedisClient, memory_repository: MemoryRepository) -> None:
        self._config = config
        self._cache = cache
        self._memory_repository = memory_repository

    async def collect(self, request: PromptRequest, intent: IntentResult, task_graph: TaskGraph) -> ResolvedContext:
        cache_key = self._cache_key(request.tenant_id, request.prompt, request.memory_keys)
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return ResolvedContext.model_validate(cached)

        memory_rows = await self._memory_repository.find_by_keys(request.tenant_id, request.memory_keys)
        recent_rows = await self._memory_repository.recent(request.tenant_id, limit=self._config.max_context_items)

        items: list[ContextItem] = [
            ContextItem(
                key="request.prompt",
                value=request.prompt,
                scope=ContextScope.REQUEST,
                score=1.0,
            ),
            ContextItem(
                key="intent.summary",
                value=intent.summary,
                scope=ContextScope.SYSTEM,
                score=0.98,
            ),
            ContextItem(
                key="task.graph",
                value=json.dumps(task_graph.model_dump(), ensure_ascii=False),
                scope=ContextScope.SYSTEM,
                score=0.96,
            ),
        ]

        for row in memory_rows:
            items.append(
                ContextItem(
                    key=row.key,
                    value=json.dumps(row.value_json, ensure_ascii=False),
                    scope=ContextScope.MEMORY,
                    score=0.9,
                )
            )

        for row in recent_rows:
            if row.key in {item.key for item in items}:
                continue
            items.append(
                ContextItem(
                    key=row.key,
                    value=json.dumps(row.value_json, ensure_ascii=False),
                    scope=ContextScope.MEMORY,
                    score=0.6,
                )
            )

        summary = "\n".join(
            [
                f"Intent: {intent.summary}",
                f"Risk: {intent.risk_level}",
                f"Context items: {len(items)}",
            ]
        )

        result = ResolvedContext(items=items, summary=summary, cache_hit=False)
        await self._cache.set(cache_key, result.model_dump(mode="json"), ttl_seconds=self._config.cache_ttl_seconds)
        return result

    def _cache_key(self, tenant_id: str, prompt: str, memory_keys: list[str]) -> str:
        payload = f"{tenant_id}:{prompt}:{','.join(sorted(memory_keys))}"
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        return f"context:{digest}"