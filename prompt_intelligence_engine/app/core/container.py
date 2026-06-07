from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from prompt_intelligence_engine.app.core.config import AppConfig
from prompt_intelligence_engine.app.infrastructure.cache.redis_client import RedisClient
from prompt_intelligence_engine.app.infrastructure.db.repositories import MemoryRepository, PromptRunRepository
from prompt_intelligence_engine.app.infrastructure.llm.factory import ProviderFactory
from prompt_intelligence_engine.app.infrastructure.queue.redis_queue import RedisJobQueue
from prompt_intelligence_engine.app.services.context_service import ContextService
from prompt_intelligence_engine.app.services.evaluator_service import EvaluatorService
from prompt_intelligence_engine.app.services.execution_service import ExecutionService
from prompt_intelligence_engine.app.services.intent_service import IntentService
from prompt_intelligence_engine.app.services.memory_service import MemoryService
from prompt_intelligence_engine.app.services.optimizer_service import OptimizerService
from prompt_intelligence_engine.app.services.orchestrator import PromptIntelligenceOrchestrator
from prompt_intelligence_engine.app.services.prompt_builder_service import PromptBuilderService
from prompt_intelligence_engine.app.services.task_graph_service import TaskGraphService


@dataclass(slots=True)
class ApplicationContainer:
    config: AppConfig
    engine: AsyncEngine
    session_factory: async_sessionmaker
    cache: RedisClient
    queue: RedisJobQueue
    provider_factory: ProviderFactory
    orchestrator: PromptIntelligenceOrchestrator
    prompt_run_repository: PromptRunRepository
    memory_repository: MemoryRepository
