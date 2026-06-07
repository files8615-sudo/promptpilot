from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import DateTime, Float, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from prompt_intelligence_engine.app.infrastructure.db.base import Base


class PromptRunORM(Base):
    __tablename__ = "prompt_runs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    tenant_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    request_id: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    input_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    intent_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    task_graph_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    context_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    prompt_bundle_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    execution_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    evaluation_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    optimization_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)


class MemoryEntryORM(Base):
    __tablename__ = "memory_entries"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    tenant_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    key: Mapped[str] = mapped_column(String(256), index=True, nullable=False)
    scope: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    value_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    tags_json: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)