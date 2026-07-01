"""
services/llm/registry.py
Provider adapter registry -- instantiates and caches LLM adapters on demand.

Usage:
    from services.llm.registry import get_adapter
    adapter = get_adapter("groq")
    if adapter and adapter.is_available():
        result = await adapter.call(system_prompt, user_message)
"""
from __future__ import annotations

import logging
from typing import Optional

from services.llm.base import LLMAdapter

logger = logging.getLogger(__name__)

_adapters: dict[str, LLMAdapter] = {}


def _load_adapters() -> dict[str, LLMAdapter]:
    """Lazily instantiate all registered provider adapters."""
    from services.llm.groq_adapter import GroqAdapter
    from services.llm.openai_adapter import OpenAIAdapter

    adapter_classes = [GroqAdapter, OpenAIAdapter]

    # LT-15: Ollama self-hosted adapter — only load if feature-flagged on
    import os
    if os.getenv("OLLAMA_ENABLED", "false").lower() in ("1", "true", "yes"):
        try:
            from services.llm.ollama_adapter import OllamaAdapter
            adapter_classes.append(OllamaAdapter)
        except ImportError as exc:
            logger.warning("OllamaAdapter could not be imported (httpx required): %s", exc)

    instances: dict[str, LLMAdapter] = {}
    for cls in adapter_classes:
        try:
            adapter = cls()
            instances[adapter.name] = adapter
            if adapter.is_available():
                logger.info("LLM adapter loaded: %s ✓", adapter.name)
            else:
                logger.debug("LLM adapter loaded but unavailable (no key): %s", adapter.name)
        except Exception as exc:
            logger.warning("Failed to load LLM adapter %s: %s", cls.__name__, exc)
    return instances


def get_adapter(provider: str) -> Optional[LLMAdapter]:
    """Return the LLM adapter for *provider*, or None if unavailable.

    Adapters are singletons -- instantiated once and cached for process lifetime.
    """
    global _adapters
    if not _adapters:
        _adapters = _load_adapters()
    return _adapters.get(provider)


def get_all_adapters() -> dict[str, LLMAdapter]:
    """Return all registered adapters keyed by provider name."""
    global _adapters
    if not _adapters:
        _adapters = _load_adapters()
    return _adapters
