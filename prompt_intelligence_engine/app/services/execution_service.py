from __future__ import annotations

import time

from prompt_intelligence_engine.app.core.config import AppConfig
from prompt_intelligence_engine.app.core.errors import ProviderError
from prompt_intelligence_engine.app.core.retries import retry_async
from prompt_intelligence_engine.app.domain.models import ExecutionArtifact, PromptBundle
from prompt_intelligence_engine.app.infrastructure.llm.base import LLMProvider
from telemetry import start_span
from metrics import observe_llm_call, observe_request_duration
from llm_resilience import ProviderFallbackChain, CircuitBreaker, retry_with_backoff


class ExecutionService:
    def __init__(self, config: AppConfig, provider_factory) -> None:
        self._config = config
        self._provider_factory = provider_factory

    async def execute(self, bundle: PromptBundle) -> ExecutionArtifact:
        # Build provider candidate list: primary first then fallbacks
        providers = [bundle.provider] + [p for p in self._provider_factory.list_provider_names() if p != bundle.provider]

        # Build circuits map
        circuits = {name: CircuitBreaker(name, failure_threshold=3, reset_timeout=30.0) for name in providers}

        async def call_fn_factory(provider_name: str):
            async def _call():
                provider = self._provider_factory.get_provider(provider_name)
                return await provider.generate(
                    bundle.messages,
                    model=bundle.model,
                    temperature=0.2,
                    timeout_seconds=self._config.llm_timeout_seconds,
                )
            return _call

        chain = ProviderFallbackChain(providers, circuits, retry_attempts=2)

        with start_span("llm_call", provider=bundle.provider, model=bundle.model, request_id=bundle.request_id, tenant=bundle.tenant_id):
            t0 = time.time()
            # execute through fallback chain
            response = await chain.execute(lambda provider_name: (lambda: self._provider_factory.get_provider(provider_name).generate(bundle.messages, model=bundle.model, temperature=0.2, timeout_seconds=self._config.llm_timeout_seconds)), idempotency_key=bundle.request_id)
            duration = time.time() - t0
            try:
                tokens = getattr(response, "token_usage", None) or getattr(response, "tokens", None) or 0
                cost = getattr(response, "estimated_cost_usd", None)
                observe_request_duration("llm_call", duration)
                observe_llm_call(response.provider, response.model, tokens, duration, cost)
            except Exception:
                observe_request_duration("llm_call", duration)

        return ExecutionArtifact(
            provider=response.provider,
            model=response.model,
            raw_output=response.content,
            latency_ms=response.latency_ms,
            token_usage=response.token_usage,
            finish_reason=response.finish_reason,
        )