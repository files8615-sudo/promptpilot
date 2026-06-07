import asyncio
from types import SimpleNamespace

import pytest
from starlette.responses import Response

from domain.models import PromptAnalysis, PromptRequest, PromptScoreCard
from middleware.bulkhead import BulkheadMiddleware
from llm_service import LLMCallResult, LLMService, LLMUsage
from services.pipeline_service import PromptPipelineService
from services import task_queue


class _AlwaysOpenBreaker:
    async def can_request(self):
        return True

    async def record_success(self):
        return None

    async def record_failure(self):
        return None


@pytest.mark.asyncio
async def test_architect_mode_retries_primary_before_fallback(monkeypatch):
    service = LLMService()
    calls = []

    monkeypatch.setattr(service, "get_routing_order", lambda preferred_provider=None: ["groq", "openai"])

    async def fail_primary(*args, **kwargs):
        calls.append("groq")
        raise RuntimeError("primary failed")

    async def succeed_fallback(*args, **kwargs):
        calls.append("openai")
        return LLMCallResult(
            provider="openai",
            model="gpt-4o-mini",
            content="ok",
            usage=LLMUsage(total_tokens=10),
            latency_ms=10,
            cost={},
        )

    monkeypatch.setattr(service, "_enhance_prompt_with_groq_detailed", fail_primary)
    monkeypatch.setattr(service, "_enhance_prompt_with_openai_detailed", succeed_fallback)

    from services import circuit_breaker

    monkeypatch.setattr(circuit_breaker, "get_circuit_breaker", lambda provider: _AlwaysOpenBreaker())

    result = await service.enhance_prompt_detailed(
        request_data={"raw_prompt": "x", "target_mode": "architect"},
        analysis_data={"complexity_level": "advanced"},
        base_prompt="x",
        provider="groq",
        fallback=True,
    )

    assert result is not None
    assert result.provider == "openai"
    assert calls == ["groq", "groq", "openai"]


@pytest.mark.asyncio
async def test_enhance_prompt_returns_cached_fallback_when_gateway_fails(monkeypatch):
    service = LLMService()

    class _FakeGatewayResponse:
        def __init__(self):
            self.provider = "groq"
            self.model = "llama-3.1-8b-instant"
            self.content = "cached enhancement"
            self.usage = LLMUsage(prompt_tokens=10, completion_tokens=20, total_tokens=30)
            self.latency_ms = 42
            self.cost = {"cost_usd": 0.01}

    async def _success(_request):
        return _FakeGatewayResponse()

    async def _fail(_request):
        raise RuntimeError("gateway down")

    service.model_gateway.call = _success
    first = await service.enhance_prompt_detailed(
        request_data={"raw_prompt": "x", "target_mode": "architect"},
        analysis_data={"complexity_level": "advanced"},
        base_prompt="x",
        provider="groq",
        fallback=True,
    )

    assert first is not None
    assert first.content == "cached enhancement"

    service.model_gateway.call = _fail
    second = await service.enhance_prompt_detailed(
        request_data={"raw_prompt": "x", "target_mode": "architect"},
        analysis_data={"complexity_level": "advanced"},
        base_prompt="x",
        provider="groq",
        fallback=True,
    )

    assert second is not None
    assert second.content == "cached enhancement"


@pytest.mark.asyncio
async def test_bulkhead_rejects_saturated_payment_lane():
    middleware = BulkheadMiddleware(app=SimpleNamespace())
    middleware._semaphores["payment"] = asyncio.Semaphore(0)

    request = SimpleNamespace(
        method="POST",
        headers={},
        url=SimpleNamespace(path="/api/jobs/enqueue"),
        state=SimpleNamespace(),
    )

    async def _call_next(_request):
        raise AssertionError("call_next should not run when the lane is saturated")

    response = await middleware.dispatch(request, _call_next)

    assert response.status_code == 429
    assert response.headers["Retry-After"] == "1"


@pytest.mark.asyncio
async def test_bulkhead_allows_available_analytics_lane():
    middleware = BulkheadMiddleware(app=SimpleNamespace())
    middleware._semaphores["analytics"] = asyncio.Semaphore(1)

    request = SimpleNamespace(
        method="GET",
        headers={},
        url=SimpleNamespace(path="/api/metrics"),
        state=SimpleNamespace(),
    )

    async def _call_next(_request):
        return Response("ok")

    response = await middleware.dispatch(request, _call_next)

    assert response.status_code == 200
    assert response.headers["X-Bulkhead-Lane"] == "analytics"


@pytest.mark.asyncio
async def test_quality_gate_forces_optimization_when_disabled(monkeypatch):
    service = PromptPipelineService()

    class _Analyzer:
        def analyze(self, request):
            return PromptAnalysis(
                normalized_goal="goal",
                task_type="research_analysis",
                domain="general",
                output_format="structured answer",
                tone="neutral",
                missing_fields=[],
                risk_flags=[],
                clarifying_questions=[],
                quality_focus=[],
                complexity_level="advanced",
            )

    class _Generator:
        def generate(self, request, analysis):
            return "initial prompt"

        def variants(self, best_prompt, request, analysis):
            return []

    class _Evaluator:
        def __init__(self):
            self.calls = 0

        def score_bundle(self, best_prompt, variants, analysis, request):
            self.calls += 1
            score = 3 if self.calls == 1 else 8
            return [
                PromptScoreCard(
                    name="best",
                    total_score=score,
                    criterion_scores={},
                    summary="",
                )
            ]

        def mode_compliance(self, mode, prompt_text):
            return {"compliance_passed": True, "failed_rules": [], "compliance_score": 9}

        def predictability(self, prompt_text, analysis, mode_compliance):
            return {"stability": "high"}

    class _Optimizer:
        def __init__(self):
            self.called = 0

        def resolve_iterations(self, request, load_tier, complexity_level):
            return 0

        async def optimize(self, request, iterations):
            self.called += 1
            return {"improved_prompt": "optimized prompt", "iterations": iterations}

    analyzer = _Analyzer()
    generator = _Generator()
    evaluator = _Evaluator()
    optimizer = _Optimizer()

    service.analyzer_service = analyzer
    service.generator_service = generator
    service.evaluator_service = evaluator
    service.optimizer_service = optimizer

    monkeypatch.setenv("QUALITY_GATE_MIN_SCORE", "7")

    request = PromptRequest(
        raw_prompt="short prompt",
        target_mode="fast",
        enable_optimization=False,
        bypass_cache=True,
    )

    result = await service.execute(request, load_tier="overloaded")

    assert optimizer.called == 1
    assert result["debugger_report"]["quality_gate_forced"] is True
    assert result["debugger_report"]["iterations"] == 1
    assert result["best_prompt"] == "optimized prompt"


@pytest.mark.asyncio
async def test_admission_degraded_on_high_queue_wait(monkeypatch):
    class _FakeRedis:
        async def get(self, key):
            if key == "v2:metrics:worker_p95_ms":
                return "100"
            if key == "v2:metrics:queue_wait_ms":
                return str(task_queue.QUEUE_WAIT_HIGH_MS + 100)
            return "0"

        async def llen(self, key):
            return 0

    async def _direct_redis_call(role, operation, timeout_seconds=0.5, fallback=None):
        try:
            return await operation()
        except Exception:
            return fallback

    monkeypatch.setattr(task_queue, "get_queue_redis_client", lambda: _FakeRedis())
    monkeypatch.setattr(task_queue, "redis_call", _direct_redis_call)

    state = await task_queue.get_admission_state()

    assert state["state"] == "degraded"
    assert state["reason"] == "high_pressure"
    assert state["queue_wait_ms"] >= task_queue.QUEUE_WAIT_HIGH_MS
