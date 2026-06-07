from __future__ import annotations

import time
from collections.abc import Sequence

import httpx

from prompt_intelligence_engine.app.domain.models import ChatMessage, ProviderName
from prompt_intelligence_engine.app.infrastructure.llm.base import LLMResponse


class AnthropicProvider:
    provider_name = ProviderName.ANTHROPIC

    def __init__(self, api_key: str, base_url: str) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        model: str,
        temperature: float,
        timeout_seconds: float,
    ) -> LLMResponse:
        start = time.perf_counter()
        system_message = next((message.content for message in messages if message.role == "system"), "")
        payload_messages = [
            {"role": message.role, "content": message.content}
            for message in messages
            if message.role != "system"
        ]

        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            response = await client.post(
                f"{self._base_url}/messages",
                headers={
                    "x-api-key": self._api_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": model,
                    "max_tokens": 4096,
                    "temperature": temperature,
                    "system": system_message,
                    "messages": payload_messages,
                },
            )
            response.raise_for_status()

        payload = response.json()
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        content = "".join(part.get("text", "") for part in payload.get("content", []))
        usage = payload.get("usage", {})
        return LLMResponse(
            content=content,
            provider=self.provider_name,
            model=model,
            latency_ms=elapsed_ms,
            token_usage={
                "prompt_tokens": int(usage.get("input_tokens", 0)),
                "completion_tokens": int(usage.get("output_tokens", 0)),
                "total_tokens": int(usage.get("input_tokens", 0)) + int(usage.get("output_tokens", 0)),
            },
            finish_reason=payload.get("stop_reason"),
        )