from __future__ import annotations

import asyncio
import random
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from prompt_intelligence_engine.app.core.errors import ProviderError
from prompt_intelligence_engine.app.domain.models import ChatMessage, ProviderName


@dataclass(slots=True)
class LLMResponse:
    content: str
    provider: ProviderName
    model: str
    latency_ms: int
    token_usage: dict[str, int]
    finish_reason: str | None = None


class LLMProvider(Protocol):
    provider_name: ProviderName

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        model: str,
        temperature: float,
        timeout_seconds: float,
    ) -> LLMResponse:
        ...


async def with_retries(operation, *, attempts: int, backoff_seconds: float):
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return await operation()
        except Exception as exc:  # deliberate: provider failures are handled centrally here
            last_error = exc
            if attempt == attempts:
                break
            await asyncio.sleep(backoff_seconds * attempt + random.uniform(0, 0.25))
    raise ProviderError(str(last_error)) from last_error