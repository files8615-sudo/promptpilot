"""
services/llm/base.py
Shared base class and data contracts for all LLM provider adapters.

All provider adapters (Groq, OpenAI, Claude, Gemini, Ollama) must implement
the LLMAdapter ABC. This ensures a uniform interface across providers, making
them individually testable and swappable.
"""
from __future__ import annotations

import os
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, AsyncIterator, Optional


@dataclass(frozen=True)
class LLMUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass(frozen=True)
class LLMCallResult:
    provider: str
    model: str
    content: str
    usage: LLMUsage
    latency_ms: int
    cost: dict[str, Any]


class LLMAdapter(ABC):
    """Abstract base class for all LLM provider adapters.

    Each provider implements:
      - is_available() -- True if the API key is configured and valid.
      - call()         -- Non-streaming single-turn call; returns LLMCallResult.
      - stream()       -- Streaming generator yielding content chunks as str.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Canonical provider name (e.g. 'groq', 'openai', 'claude')."""

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if this provider is configured and ready to use."""

    @abstractmethod
    async def call(
        self,
        system_prompt: str,
        user_message: str,
        model: Optional[str] = None,
        max_tokens: int = 1000,
        temperature: float = 0.1,
    ) -> Optional[LLMCallResult]:
        """Single-turn, non-streaming LLM call. Returns None on unrecoverable failure."""

    @abstractmethod
    async def stream(
        self,
        system_prompt: str,
        user_message: str,
        model: Optional[str] = None,
        max_tokens: int = 1000,
        temperature: float = 0.1,
    ) -> AsyncIterator[str]:
        """Streaming async generator yielding content delta chunks."""

    @staticmethod
    def _is_real_key(key: str) -> bool:
        """Validate that a key is a real secret and not a placeholder."""
        return bool(key and not key.startswith("your_") and len(key) > 20)
