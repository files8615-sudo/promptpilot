"""
Unified Token Counter -- v2.4.0 FIX-1D

Single source of truth for token estimation across the entire pipeline.
Used by TokenBudgetGate, pipeline_service cost reporting, and ROI auditing.

Strategy:
    1. tiktoken (accurate, requires extra dependency)
    2. word-count × 1.3 (fast fallback, conservative overcount)

This replaces the inconsistency where pipeline_service used len(text)//4
and token_budget.py used words × 1.3.
"""
from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

_encoder = None
_use_tiktoken = False


def _init_encoder():
    global _encoder, _use_tiktoken
    if _encoder is not None or _use_tiktoken:
        return
    try:
        import tiktoken
        _encoder = tiktoken.get_encoding("cl100k_base")
        _use_tiktoken = True
        logger.info("token_counter: using tiktoken (cl100k_base)")
    except ImportError:
        _use_tiktoken = False
        logger.info("token_counter: tiktoken not available, using word-count fallback")


def count_tokens(text: str) -> int:
    """
    Unified token count estimation.

    Returns a conservative token count suitable for budget gating.
    Uses tiktoken if available, else word-count × 1.3.
    """
    if not text:
        return 0
    _init_encoder()
    if _use_tiktoken and _encoder is not None:
        return len(_encoder.encode(text))
    # Fallback: word count × 1.3 (conservative overcount)
    words = len(re.findall(r"\S+", text))
    return max(1, int(words * 1.3))
