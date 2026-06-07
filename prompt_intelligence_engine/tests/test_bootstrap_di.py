from __future__ import annotations

from types import SimpleNamespace

import pytest

from prompt_intelligence_engine.app.bootstrap import build_container
from prompt_intelligence_engine.app.core.config import AppConfig


class _FakeAsyncResource:
    async def connect(self) -> None:
        return None


class _CaptureOrchestrator:
    last_kwargs = None

    def __init__(self, **kwargs):
        type(self).last_kwargs = kwargs


async def _noop_async(*args, **kwargs) -> None:
    return None


@pytest.mark.asyncio
async def test_bootstrap_injects_prompt_refiner(monkeypatch) -> None:
    from prompt_intelligence_engine.app import bootstrap as bootstrap_module

    monkeypatch.setattr(bootstrap_module, "build_engine", lambda config: SimpleNamespace(name="engine"))
    monkeypatch.setattr(bootstrap_module, "build_session_factory", lambda engine: SimpleNamespace(name="session_factory"))
    monkeypatch.setattr(bootstrap_module, "RedisClient", lambda config: _FakeAsyncResource())
    monkeypatch.setattr(bootstrap_module, "RedisJobQueue", lambda config: _FakeAsyncResource())
    monkeypatch.setattr(bootstrap_module, "ProviderFactory", lambda config: SimpleNamespace(name="provider_factory"))
    monkeypatch.setattr(bootstrap_module, "IntentService", lambda: SimpleNamespace(name="intent_service"))
    monkeypatch.setattr(bootstrap_module, "TaskGraphService", lambda: SimpleNamespace(name="task_graph_service"))
    monkeypatch.setattr(bootstrap_module, "PromptRunRepository", lambda session_factory: SimpleNamespace(name="prompt_run_repository"))
    monkeypatch.setattr(bootstrap_module, "MemoryRepository", lambda session_factory: SimpleNamespace(name="memory_repository"))
    monkeypatch.setattr(bootstrap_module, "ContextService", lambda config, cache, memory_repository: SimpleNamespace(name="context_service"))
    monkeypatch.setattr(bootstrap_module, "PromptBuilderService", lambda: SimpleNamespace(name="prompt_builder_service"))
    monkeypatch.setattr(bootstrap_module, "ExecutionService", lambda config, provider_factory: SimpleNamespace(name="execution_service"))
    monkeypatch.setattr(bootstrap_module, "EvaluatorService", lambda config, provider_factory: SimpleNamespace(name="evaluator_service"))
    monkeypatch.setattr(bootstrap_module, "OptimizerService", lambda: SimpleNamespace(name="optimizer_service"))
    monkeypatch.setattr(bootstrap_module, "MemoryService", lambda config, memory_repository, prompt_run_repository: SimpleNamespace(name="memory_service"))
    monkeypatch.setattr(bootstrap_module, "PromptRefiner", lambda: SimpleNamespace(name="prompt_refiner"))
    monkeypatch.setattr(bootstrap_module, "IterativePromptOptimizer", lambda config, evaluator_service, prompt_refiner: SimpleNamespace(name="iterative_optimizer", prompt_refiner=prompt_refiner))
    monkeypatch.setattr(bootstrap_module, "PromptIntelligenceOrchestrator", _CaptureOrchestrator)
    monkeypatch.setattr(bootstrap_module, "create_schema", _noop_async)

    config = AppConfig(environment="development")

    container = await build_container(config)

    assert container.orchestrator is not None
    assert _CaptureOrchestrator.last_kwargs["prompt_refiner"].name == "prompt_refiner"
    assert _CaptureOrchestrator.last_kwargs["iterative_optimizer"].prompt_refiner.name == "prompt_refiner"
