"""LLM resilience utilities: circuit breaker, fallback chain, idempotency helpers.

This module provides a conservative, production-ready circuit breaker and
fallback orchestration for LLM providers. It is designed to be simple and
usable synchronously or asynchronously by the execution layer.
"""
from __future__ import annotations

import asyncio
import time
import logging
from typing import Callable, Any, Optional, Dict, List

logger = logging.getLogger(__name__)


class CircuitState:
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitBreaker:
    """Simple circuit breaker per provider.

    - Counts consecutive failures
    - Opens when failures >= threshold
    - Stays open for `reset_timeout` seconds
    - Moves to half-open and allows a trial call
    """

    def __init__(self, name: str, failure_threshold: int = 5, reset_timeout: float = 30.0, half_open_success_threshold: int = 1):
        self.name = name
        self.failure_threshold = failure_threshold
        self.reset_timeout = reset_timeout
        self.half_open_success_threshold = half_open_success_threshold

        self._state = CircuitState.CLOSED
        self._consecutive_failures = 0
        self._last_failure_time = 0.0
        self._half_open_successes = 0
        self._lock = asyncio.Lock()

    @property
    def state(self) -> str:
        return self._state

    async def _open(self):
        self._state = CircuitState.OPEN
        self._last_failure_time = time.time()
        logger.warning("Circuit %s opened", self.name)

    async def _close(self):
        self._state = CircuitState.CLOSED
        self._consecutive_failures = 0
        self._half_open_successes = 0
        logger.info("Circuit %s closed", self.name)

    async def _half_open(self):
        self._state = CircuitState.HALF_OPEN
        self._half_open_successes = 0
        logger.info("Circuit %s half-open (trial)", self.name)

    async def call(self, fn: Callable[..., Any], *args, **kwargs) -> Any:
        """Execute function guarded by the circuit breaker.

        If circuit is OPEN and reset_timeout hasn't elapsed, raise CircuitOpen.
        """
        async with self._lock:
            now = time.time()
            if self._state == CircuitState.OPEN:
                if now - self._last_failure_time >= self.reset_timeout:
                    await self._half_open()
                else:
                    raise CircuitOpenError(f"Circuit {self.name} is open")

        try:
            result = await fn(*args, **kwargs) if asyncio.iscoroutinefunction(fn) else fn(*args, **kwargs)
        except Exception as exc:
            async with self._lock:
                self._consecutive_failures += 1
                if self._consecutive_failures >= self.failure_threshold:
                    await self._open()
            raise
        else:
            async with self._lock:
                if self._state == CircuitState.HALF_OPEN:
                    self._half_open_successes += 1
                    if self._half_open_successes >= self.half_open_success_threshold:
                        await self._close()
                else:
                    self._consecutive_failures = 0
            return result


class CircuitOpenError(Exception):
    pass


async def retry_with_backoff(fn: Callable[..., Any], attempts: int = 3, base_delay: float = 0.5, max_delay: float = 10.0, exceptions: tuple = (Exception,), idempotency_key: Optional[str] = None):
    """Retry coroutine/function with exponential backoff.

    Returns the underlying result or raises the last exception.
    """
    last_exc = None
    for attempt in range(1, attempts + 1):
        try:
            return await fn() if asyncio.iscoroutinefunction(fn) else fn()
        except exceptions as exc:
            last_exc = exc
            backoff = min(max_delay, base_delay * (2 ** (attempt - 1)))
            jitter = backoff * 0.1 * (0.5 - (time.time() % 1))
            wait = max(0.0, backoff + jitter)
            logger.warning("Retry attempt %d/%d failed (idempotency=%s): %s; sleeping %.2fs", attempt, attempts, idempotency_key, exc, wait)
            if attempt == attempts:
                break
            await asyncio.sleep(wait)
    raise last_exc


class ProviderFallbackChain:
    """Orchestrates fallback between multiple providers.

    Usage:
        chain = ProviderFallbackChain([provider_a, provider_b], circuit_map)
        result = await chain.execute(bundle)
    """

    def __init__(self, providers: List[str], circuit_map: Dict[str, CircuitBreaker], retry_attempts: int = 2):
        self.providers = providers
        self.circuit_map = circuit_map
        self.retry_attempts = retry_attempts

    async def execute(self, call_fn_factory: Callable[[str], Callable[..., Any]], idempotency_key: Optional[str] = None):
        """call_fn_factory(provider_name) -> callable that performs the provider call."""
        last_exc = None
        for provider in self.providers:
            cb = self.circuit_map.get(provider)
            call_fn = call_fn_factory(provider)
            try:
                if cb:
                    # Use circuit breaker with retries
                    async def _run_with_retry():
                        return await retry_with_backoff(call_fn, attempts=self.retry_attempts + 1, base_delay=0.5, exceptions=(Exception,), idempotency_key=idempotency_key)
                    return await cb.call(_run_with_retry)
                else:
                    return await retry_with_backoff(call_fn, attempts=self.retry_attempts + 1, base_delay=0.5, exceptions=(Exception,), idempotency_key=idempotency_key)
            except CircuitOpenError:
                logger.warning("Provider %s circuit is open -- skipping to next provider", provider)
                last_exc = CircuitOpenError(provider)
                continue
            except Exception as exc:
                last_exc = exc
                logger.warning("Provider %s failed: %s -- trying next provider", provider, exc)
                continue

        # All providers failed -- raise the last exception
        raise last_exc or RuntimeError("No providers available")
