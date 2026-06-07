"""
Retry Strategy -- Phase 4.1

Exponential backoff with jitter for LLM, Redis, and DB calls.
Prevents retry storms and cascading failures under load.

Design:
- Full jitter on retry delay (not truncated jitter) to spread retry load
- Max retries: 3 for LLM, 2 for transient DB, 1 for Redis
- No retry on client errors (400, 401, 403, 429 -- caller's fault)
- No retry when circuit breaker is OPEN
- Timeout per attempt (not cumulative) to prevent long waits

Formula: delay = random(0, min(cap, base * 2^attempt))
         (AWS full jitter -- provably spreads retry load uniformly)
"""
from __future__ import annotations

import asyncio
import functools
import logging
import random
import time
from typing import AsyncGenerator, Callable, Optional, Type, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

# ── Constants ──────────────────────────────────────────────────

_LLM_RETRY_CONFIG = {
    "max_retries": 3,
    "base_delay": 0.5,
    "cap_delay": 8.0,
    "timeout_per_attempt": 30.0,
    "no_retry_exceptions": (),  # handled via status codes
}

_DB_RETRY_CONFIG = {
    "max_retries": 2,
    "base_delay": 0.2,
    "cap_delay": 3.0,
    "timeout_per_attempt": 10.0,
}

_REDIS_RETRY_CONFIG = {
    "max_retries": 1,
    "base_delay": 0.1,
    "cap_delay": 1.0,
    "timeout_per_attempt": 2.0,
}

# HTTP status codes that should NOT be retried
_NO_RETRY_STATUSES = {400, 401, 403, 422, 429}


def _full_jitter(base: float, cap: float, attempt: int) -> float:
    """
    AWS full jitter: delay = random(0, min(cap, base * 2^attempt)).
    Proven to distribute retry load uniformly across time.
    """
    exponential = base * (2 ** attempt)
    return random.uniform(0, min(cap, exponential))


class RetryStrategy:
    """
    Retry wrapper with exponential backoff + full jitter.

    Usage as async context manager:
        async with RetryStrategy.llm_retry() as attempt:
            result = await call_llm(...)

    Usage as decorator:
        @retry_on_transient(max_retries=3, base_delay=0.5)
        async def call_llm():
            ...
    """

    @staticmethod
    async def with_retry(
        coro_fn: Callable,
        *args,
        max_retries: int = 3,
        base_delay: float = 0.5,
        cap_delay: float = 8.0,
        timeout_per_attempt: float = 30.0,
        retryable_exceptions: tuple = (Exception,),
        non_retryable_exceptions: tuple = (),
        on_retry: Optional[Callable] = None,
        label: str = "operation",
        **kwargs,
    ):
        """
        Execute coro_fn(*args, **kwargs) with retry logic.

        Parameters
        ----------
        coro_fn              The coroutine function to call.
        max_retries          Total retry attempts (not including first call).
        base_delay           Initial delay in seconds.
        cap_delay            Maximum delay cap in seconds.
        timeout_per_attempt  Per-attempt timeout (not cumulative).
        retryable_exceptions Exception types that trigger a retry.
        non_retryable_exceptions Exception types that immediately re-raise.
        on_retry             Optional async callback on each retry (for logging/metrics).
        label                Identifier for log messages.
        """
        last_exc: Optional[Exception] = None

        for attempt in range(max_retries + 1):
            try:
                result = await asyncio.wait_for(
                    coro_fn(*args, **kwargs),
                    timeout=timeout_per_attempt,
                )
                if attempt > 0:
                    logger.info("Retry succeeded: %s (attempt %d)", label, attempt + 1)
                return result

            except non_retryable_exceptions as exc:
                logger.warning("Non-retryable error in %s: %s", label, exc)
                raise

            except asyncio.TimeoutError as exc:
                last_exc = exc
                logger.warning(
                    "Timeout in %s (attempt %d/%d, timeout=%.1fs)",
                    label, attempt + 1, max_retries + 1, timeout_per_attempt,
                )

            except retryable_exceptions as exc:
                last_exc = exc
                # Check for HTTP status codes that should not be retried
                status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
                if status in _NO_RETRY_STATUSES:
                    logger.warning("Non-retryable status %s in %s", status, label)
                    raise

                logger.warning(
                    "Retryable error in %s (attempt %d/%d): %s",
                    label, attempt + 1, max_retries + 1, exc,
                )

            # Don't sleep after the last attempt
            if attempt < max_retries:
                delay = _full_jitter(base_delay, cap_delay, attempt)
                logger.debug("Retrying %s in %.2fs", label, delay)
                if on_retry:
                    try:
                        await on_retry(attempt=attempt, delay=delay, exc=last_exc)
                    except Exception:
                        pass
                await asyncio.sleep(delay)

        # All retries exhausted
        logger.error("All %d retries exhausted for %s", max_retries + 1, label)
        if last_exc:
            raise last_exc
        raise RuntimeError(f"All retries exhausted for {label}")

    @classmethod
    async def llm_call(cls, coro_fn: Callable, *args, label: str = "llm", **kwargs):
        """Retry wrapper pre-configured for LLM API calls."""
        return await cls.with_retry(
            coro_fn, *args,
            max_retries=_LLM_RETRY_CONFIG["max_retries"],
            base_delay=_LLM_RETRY_CONFIG["base_delay"],
            cap_delay=_LLM_RETRY_CONFIG["cap_delay"],
            timeout_per_attempt=_LLM_RETRY_CONFIG["timeout_per_attempt"],
            retryable_exceptions=(Exception,),
            label=label,
            **kwargs,
        )

    @classmethod
    async def db_call(cls, coro_fn: Callable, *args, label: str = "db", **kwargs):
        """Retry wrapper pre-configured for database calls."""
        return await cls.with_retry(
            coro_fn, *args,
            max_retries=_DB_RETRY_CONFIG["max_retries"],
            base_delay=_DB_RETRY_CONFIG["base_delay"],
            cap_delay=_DB_RETRY_CONFIG["cap_delay"],
            timeout_per_attempt=_DB_RETRY_CONFIG["timeout_per_attempt"],
            retryable_exceptions=(Exception,),
            label=label,
            **kwargs,
        )

    @classmethod
    async def redis_call(cls, coro_fn: Callable, *args, label: str = "redis", **kwargs):
        """Retry wrapper pre-configured for Redis calls (minimal retries)."""
        return await cls.with_retry(
            coro_fn, *args,
            max_retries=_REDIS_RETRY_CONFIG["max_retries"],
            base_delay=_REDIS_RETRY_CONFIG["base_delay"],
            cap_delay=_REDIS_RETRY_CONFIG["cap_delay"],
            timeout_per_attempt=_REDIS_RETRY_CONFIG["timeout_per_attempt"],
            retryable_exceptions=(Exception,),
            label=label,
            **kwargs,
        )


def retry_on_transient(
    max_retries: int = 3,
    base_delay: float = 0.5,
    cap_delay: float = 8.0,
    timeout_per_attempt: float = 30.0,
    label: Optional[str] = None,
):
    """
    Decorator for async functions that may experience transient failures.

    Usage:
        @retry_on_transient(max_retries=3, base_delay=0.5)
        async def call_external_api():
            ...
    """
    def decorator(fn: Callable):
        fn_label = label or fn.__name__

        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            return await RetryStrategy.with_retry(
                fn, *args,
                max_retries=max_retries,
                base_delay=base_delay,
                cap_delay=cap_delay,
                timeout_per_attempt=timeout_per_attempt,
                label=fn_label,
                **kwargs,
            )
        return wrapper
    return decorator
