from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncEngine

from prompt_intelligence_engine.app.infrastructure.db.base import Base


async def create_schema(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)