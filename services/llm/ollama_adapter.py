"""
services/llm/ollama_adapter.py
================================
LT-15: Ollama self-hosted LLM adapter.

Allows users on the BYOK (Bring Your Own Key) or self-hosted plan tier to
route requests to a local or private Ollama instance instead of cloud providers.

Why Ollama support?
------------------
- Privacy-first users: no data leaves the user's infrastructure
- Cost: Ollama runs open-source models at zero per-token cost
- Latency: local models can be faster for short prompts on GPU hardware
- Model choice: Llama 3, Mistral, Mixtral, CodeLlama, Gemma, etc.

Configuration (per user, stored in UserSettings or as env override)
--------------------------------------------------------------------
  OLLAMA_BASE_URL     = http://localhost:11434   (Ollama API endpoint)
  OLLAMA_DEFAULT_MODEL = llama3.2               (fallback model name)
  OLLAMA_TIMEOUT_SECONDS = 60                   (request timeout)
  OLLAMA_ENABLED = true                         (feature flag)

Ollama API compatibility
------------------------
Ollama exposes an OpenAI-compatible /v1/chat/completions endpoint (since 0.1.14).
This adapter uses that endpoint so the integration stays thin and compatible
with future Ollama versions without custom protocol handling.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, AsyncIterator, Optional

from services.llm.base import LLMAdapter, LLMCallResult, LLMUsage

logger = logging.getLogger(__name__)

_OLLAMA_ENABLED       = os.getenv("OLLAMA_ENABLED", "false").lower() in ("1", "true", "yes")
_OLLAMA_BASE_URL      = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
_OLLAMA_DEFAULT_MODEL = os.getenv("OLLAMA_DEFAULT_MODEL", "llama3.2")
_OLLAMA_TIMEOUT       = int(os.getenv("OLLAMA_TIMEOUT_SECONDS", "60"))


class OllamaAdapter(LLMAdapter):
    """
    OpenAI-compatible adapter for self-hosted Ollama instances.

    Uses httpx for async HTTP calls to Ollama's /v1/chat/completions endpoint.
    Falls back gracefully if Ollama is unreachable.
    """

    def __init__(self, base_url: Optional[str] = None, model: Optional[str] = None) -> None:
        self._base_url = (base_url or _OLLAMA_BASE_URL).rstrip("/")
        self._default_model = model or _OLLAMA_DEFAULT_MODEL

    @property
    def name(self) -> str:
        return "ollama"

    def is_available(self) -> bool:
        """Ollama is available if the feature flag is on and the endpoint is reachable."""
        if not _OLLAMA_ENABLED:
            return False
        try:
            import httpx
            # Quick HEAD check — does not list models but confirms Ollama is up
            resp = httpx.head(f"{self._base_url}/api/version", timeout=2.0)
            return resp.status_code < 500
        except Exception:
            return False

    async def call(
        self,
        system_prompt: str,
        user_message: str,
        model: Optional[str] = None,
        max_tokens: int = 1000,
        temperature: float = 0.1,
    ) -> Optional[LLMCallResult]:
        """Non-streaming call to Ollama's OpenAI-compatible endpoint."""
        model_name = model or self._default_model
        t0 = time.monotonic()

        try:
            import httpx
            payload = {
                "model": model_name,
                "messages": [
                    {"role": "system",  "content": system_prompt},
                    {"role": "user",    "content": user_message},
                ],
                "max_tokens": max_tokens,
                "temperature": temperature,
                "stream": False,
            }

            async with httpx.AsyncClient(timeout=_OLLAMA_TIMEOUT) as client:
                response = await client.post(
                    f"{self._base_url}/v1/chat/completions",
                    json=payload,
                )
                response.raise_for_status()
                data: dict = response.json()

            content = data["choices"][0]["message"]["content"]
            usage_raw = data.get("usage", {})
            usage = LLMUsage(
                prompt_tokens=usage_raw.get("prompt_tokens", 0),
                completion_tokens=usage_raw.get("completion_tokens", 0),
                total_tokens=usage_raw.get("total_tokens", 0),
            )
            latency_ms = int((time.monotonic() - t0) * 1000)

            return LLMCallResult(
                provider="ollama",
                model=model_name,
                content=content,
                usage=usage,
                latency_ms=latency_ms,
                cost={"input_cost": 0.0, "output_cost": 0.0, "total_cost": 0.0},  # free
            )

        except ImportError:
            logger.error("OllamaAdapter: httpx is not installed. Run: pip install httpx")
            return None
        except Exception as exc:
            logger.error("OllamaAdapter: call failed model=%s error=%s", model_name, exc)
            return None

    async def stream(
        self,
        system_prompt: str,
        user_message: str,
        model: Optional[str] = None,
        max_tokens: int = 1000,
        temperature: float = 0.1,
    ) -> AsyncIterator[str]:
        """Streaming call — yields content delta chunks as strings."""
        model_name = model or self._default_model

        try:
            import httpx
            payload = {
                "model": model_name,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user",   "content": user_message},
                ],
                "max_tokens": max_tokens,
                "temperature": temperature,
                "stream": True,
            }

            async with httpx.AsyncClient(timeout=_OLLAMA_TIMEOUT) as client:
                async with client.stream(
                    "POST",
                    f"{self._base_url}/v1/chat/completions",
                    json=payload,
                ) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        raw = line[5:].strip()
                        if raw == "[DONE]":
                            break
                        try:
                            import json
                            event = json.loads(raw)
                            delta = event["choices"][0].get("delta", {}).get("content")
                            if delta:
                                yield delta
                        except Exception:
                            continue

        except ImportError:
            logger.error("OllamaAdapter.stream: httpx not installed")
        except Exception as exc:
            logger.error("OllamaAdapter.stream: failed model=%s error=%s", model_name, exc)

    async def list_models(self) -> list[str]:
        """Return a list of model names available on this Ollama instance."""
        try:
            import httpx
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(f"{self._base_url}/api/tags")
                resp.raise_for_status()
                data = resp.json()
                return [m["name"] for m in data.get("models", [])]
        except Exception as exc:
            logger.warning("OllamaAdapter.list_models failed: %s", exc)
            return []
