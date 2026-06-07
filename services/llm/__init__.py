"""
services/llm/__init__.py
Adapter package for LLM provider integrations.

This package extracts provider-specific logic from the monolithic llm_service.py
into focused, testable modules. llm_service.py imports from here.
"""
from services.llm.base import LLMAdapter, LLMCallResult, LLMUsage  # noqa: F401
from services.llm.registry import get_adapter  # noqa: F401
