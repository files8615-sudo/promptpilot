from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from prompt_intelligence_engine.app.domain.models import MemoryEntry, PipelineResult
from prompt_intelligence_engine.app.infrastructure.db.models import MemoryEntryORM, PromptRunORM


class PromptRunRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def create(self, payload: PipelineResult, tenant_id: str, user_id: str, input_prompt: str) -> PromptRunORM:
        async with self._session_factory() as session:
            record = PromptRunORM(
                tenant_id=tenant_id,
                user_id=user_id,
                request_id=payload.request_id,
                input_prompt=input_prompt,
                intent_json=payload.intent.model_dump(mode="json"),
                task_graph_json=payload.task_graph.model_dump(mode="json"),
                context_json=payload.context.model_dump(mode="json"),
                prompt_bundle_json=payload.prompt_bundle.model_dump(mode="json"),
                execution_json=payload.execution.model_dump(mode="json"),
                evaluation_json=payload.evaluation.model_dump(mode="json"),
                optimization_json=payload.optimization.model_dump(mode="json"),
                provider=payload.execution.provider.value,
                model=payload.execution.model,
                score=payload.evaluation.score,
            )
            session.add(record)
            await session.commit()
            await session.refresh(record)
            return record

    async def get_by_request_id(self, request_id: str) -> PromptRunORM | None:
        async with self._session_factory() as session:
            result = await session.execute(select(PromptRunORM).where(PromptRunORM.request_id == request_id))
            return result.scalar_one_or_none()

    async def recent_for_tenant(self, tenant_id: str, limit: int = 20) -> Sequence[PromptRunORM]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(PromptRunORM).where(PromptRunORM.tenant_id == tenant_id).order_by(desc(PromptRunORM.created_at)).limit(limit)
            )
            return result.scalars().all()


class MemoryRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def upsert(self, entry: MemoryEntry, tenant_id: str) -> MemoryEntryORM:
        async with self._session_factory() as session:
            result = await session.execute(
                select(MemoryEntryORM).where(MemoryEntryORM.tenant_id == tenant_id, MemoryEntryORM.key == entry.key)
            )
            record = result.scalar_one_or_none()
            if record is None:
                record = MemoryEntryORM(
                    tenant_id=tenant_id,
                    key=entry.key,
                    scope=entry.scope.value,
                    value_json=entry.value,
                    tags_json=entry.tags,
                )
                session.add(record)
            else:
                record.scope = entry.scope.value
                record.value_json = entry.value
                record.tags_json = entry.tags

            await session.commit()
            await session.refresh(record)
            return record

    async def find_by_keys(self, tenant_id: str, keys: list[str]) -> list[MemoryEntryORM]:
        if not keys:
            return []
        async with self._session_factory() as session:
            result = await session.execute(
                select(MemoryEntryORM).where(MemoryEntryORM.tenant_id == tenant_id, MemoryEntryORM.key.in_(keys))
            )
            return list(result.scalars().all())

    async def recent(self, tenant_id: str, limit: int = 20) -> list[MemoryEntryORM]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(MemoryEntryORM).where(MemoryEntryORM.tenant_id == tenant_id).order_by(desc(MemoryEntryORM.updated_at)).limit(limit)
            )
            return list(result.scalars().all())