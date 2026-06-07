from __future__ import annotations

from prompt_intelligence_engine.app.core.config import AppConfig
from prompt_intelligence_engine.app.core.container import ApplicationContainer
from prompt_intelligence_engine.app.infrastructure.cache.redis_client import RedisClient
from prompt_intelligence_engine.app.infrastructure.db.bootstrap import create_schema
from prompt_intelligence_engine.app.infrastructure.db.repositories import MemoryRepository, PromptRunRepository
from prompt_intelligence_engine.app.infrastructure.db.session import build_engine, build_session_factory
from prompt_intelligence_engine.app.infrastructure.llm.factory import ProviderFactory
from prompt_intelligence_engine.app.infrastructure.queue.redis_queue import RedisJobQueue
from prompt_intelligence_engine.app.services.context_service import ContextService
from prompt_intelligence_engine.app.services.evaluator_service import EvaluatorService
from prompt_intelligence_engine.app.services.execution_service import ExecutionService
from prompt_intelligence_engine.app.services.intent_compiler import IntentCompiler
from prompt_intelligence_engine.app.services.memory_service import MemoryService
from prompt_intelligence_engine.app.services.optimizer_service import OptimizerService
from prompt_intelligence_engine.app.services.orchestrator import PromptIntelligenceOrchestrator
from prompt_intelligence_engine.app.services.prompt_builder_service import PromptBuilderService
from prompt_intelligence_engine.app.services.prompt_refiner import PromptRefiner
from prompt_intelligence_engine.app.services.task_graph_builder import TaskGraphBuilder
from prompt_intelligence_engine.app.services.optimizer import IterativePromptOptimizer


async def build_container(config: AppConfig) -> ApplicationContainer:
    engine = build_engine(config)
    session_factory = build_session_factory(engine)
    cache = RedisClient(config)
    queue = RedisJobQueue(config)
    await cache.connect()
    await queue.connect()

    provider_factory = ProviderFactory(config)
    intent_compiler = IntentCompiler(config, provider_factory)
    task_graph_builder = TaskGraphBuilder(config, provider_factory)

    prompt_run_repository = PromptRunRepository(session_factory)
    memory_repository = MemoryRepository(session_factory)
    context_service = ContextService(config, cache, memory_repository)
    prompt_builder_service = PromptBuilderService()
    execution_service = ExecutionService(config, provider_factory)
    evaluator_service = EvaluatorService(config, provider_factory)
    optimizer_service = OptimizerService()
    memory_service = MemoryService(config, memory_repository, prompt_run_repository)
    prompt_refiner = PromptRefiner()
    iterative_optimizer = IterativePromptOptimizer(config, evaluator_service, prompt_refiner)

    orchestrator = PromptIntelligenceOrchestrator(
        config=config,
        intent_service=intent_compiler,
        task_graph_service=task_graph_builder,
        context_service=context_service,
        prompt_builder_service=prompt_builder_service,
        execution_service=execution_service,
        evaluator_service=evaluator_service,
        optimizer_service=optimizer_service,
        memory_service=memory_service,
        provider_factory=provider_factory,
        prompt_refiner=prompt_refiner,
        iterative_optimizer=iterative_optimizer,
    )

    if config.environment != "production":
        await create_schema(engine)

    return ApplicationContainer(
        config=config,
        engine=engine,
        session_factory=session_factory,
        cache=cache,
        queue=queue,
        provider_factory=provider_factory,
        orchestrator=orchestrator,
        prompt_run_repository=prompt_run_repository,
        memory_repository=memory_repository,
    )