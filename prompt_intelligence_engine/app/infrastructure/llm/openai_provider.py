from __future__ import annotations

import time
from collections.abc import Sequence

from openai import AsyncOpenAI

from prompt_intelligence_engine.app.domain.models import ChatMessage, ProviderName
from prompt_intelligence_engine.app.infrastructure.llm.base import LLMResponse


class OpenAIProvider:
    provider_name = ProviderName.OPENAI

    def __init__(self, api_key: str, base_url: str) -> None:
        self._client = AsyncOpenAI(api_key=api_key, base_url=base_url)

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        model: str,
        temperature: float,
        timeout_seconds: float,
    ) -> LLMResponse:
        start = time.perf_counter()
        response = await self._client.chat.completions.create(
            model=model,
            messages=[{"role": message.role, "content": message.content} for message in messages],
            temperature=temperature,
            timeout=timeout_seconds,
        )
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        choice = response.choices[0]
        usage = response.usage.model_dump() if response.usage is not None else {}
        return LLMResponse(
            content=choice.message.content or "",
            provider=self.provider_name,
            model=model,
            latency_ms=elapsed_ms,
            token_usage={
                "prompt_tokens": int(usage.get("prompt_tokens", 0)),
                "completion_tokens": int(usage.get("completion_tokens", 0)),
                "total_tokens": int(usage.get("total_tokens", 0)),
            },
            finish_reason=choice.finish_reason,
        )