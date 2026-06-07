"""
services/llm/openai_adapter.py
OpenAI provider adapter implementing the LLMAdapter interface.
"""
from __future__ import annotations

import os
import time
import logging
from typing import AsyncIterator, Optional

from services.llm.base import LLMAdapter, LLMCallResult, LLMUsage
from services.costing import build_cost_breakdown

logger = logging.getLogger(__name__)


class OpenAIAdapter(LLMAdapter):
    """Adapter for the OpenAI API."""

    name = "openai"
    DEFAULT_MODEL = "gpt-4"

    def __init__(self) -> None:
        self._client = None
        key = os.getenv("OPENAI_API_KEY", "")
        if self._is_real_key(key):
            try:
                from openai import AsyncOpenAI
                self._client = AsyncOpenAI(api_key=key)
            except ImportError:
                logger.warning("openai package not installed; OpenAI provider disabled.")

    def is_available(self) -> bool:
        return self._client is not None

    async def call(
        self,
        system_prompt: str,
        user_message: str,
        model: Optional[str] = None,
        max_tokens: int = 1000,
        temperature: float = 0.1,
    ) -> Optional[LLMCallResult]:
        if not self._client:
            return None
        model_name = model or os.getenv("OPENAI_MODEL", self.DEFAULT_MODEL)
        t0 = time.perf_counter()
        try:
            response = await self._client.chat.completions.create(
                model=model_name,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_message},
                ],
                max_tokens=max_tokens,
                temperature=temperature,
            )
        except Exception as exc:
            logger.warning("OpenAI call failed: %s", exc)
            return None

        latency_ms = int((time.perf_counter() - t0) * 1000)
        content = (response.choices[0].message.content or "").strip()
        usage_obj = getattr(response, "usage", None)
        prompt_t = int(getattr(usage_obj, "prompt_tokens", 0) or 0)
        completion_t = int(getattr(usage_obj, "completion_tokens", 0) or 0)
        usage = LLMUsage(
            prompt_tokens=prompt_t,
            completion_tokens=completion_t,
            total_tokens=prompt_t + completion_t,
        )
        cost = build_cost_breakdown(self.name, model_name, prompt_t, completion_t)
        return LLMCallResult(
            provider=self.name,
            model=model_name,
            content=content,
            usage=usage,
            latency_ms=latency_ms,
            cost=cost,
        )

    async def stream(
        self,
        system_prompt: str,
        user_message: str,
        model: Optional[str] = None,
        max_tokens: int = 1000,
        temperature: float = 0.1,
    ) -> AsyncIterator[str]:
        if not self._client:
            return
        model_name = model or os.getenv("OPENAI_MODEL", self.DEFAULT_MODEL)
        try:
            response = await self._client.chat.completions.create(
                model=model_name,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_message},
                ],
                max_tokens=max_tokens,
                temperature=temperature,
                stream=True,
            )
            async for chunk in response:
                delta = chunk.choices[0].delta.content
                if delta:
                    yield delta
        except Exception as exc:
            logger.warning("OpenAI stream failed: %s", exc)
