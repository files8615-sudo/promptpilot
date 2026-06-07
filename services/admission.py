"""
Admission Control -- Token Bucket Gate

Sits in front of the rate limiter and main handler. Acts as a global
RPS cap that fails fast with 503 before any database or Redis I/O is
touched. This protects downstream services during traffic spikes.

Usage:
    from services.admission import AdmissionGate, get_global_gate

    # In FastAPI startup (api.py lifespan):
    app.state.admission = get_global_gate()

    # In route handlers or middleware:
    gate = app.state.admission
    if not await gate.acquire():
        raise HTTPException(status_code=503, detail="Service at capacity. Retry shortly.")
"""
from __future__ import annotations

import asyncio
import os
import time
import logging
from typing import Optional

logger = logging.getLogger(__name__)


class TokenBucketAdmission:
    """
    Async token bucket for global RPS admission control.

    Properties:
    - rate: tokens refilled per second
    - burst: maximum token accumulation (absorbs traffic spikes)
    - At steady state: allows up to `rate` RPS.
    - During burst: allows up to `burst` requests instantly before throttling.

    Thread-Safety: asyncio.Lock ensures correctness under Uvicorn's event loop.
    Does NOT use threading locks -- safe for coroutine-only usage.
    """

    def __init__(self, rate: float = 3000.0, burst: float = 500.0):
        self._rate = rate         # tokens / second
        self._burst = burst       # max token bucket size
        self._tokens = burst      # start full
        self._last_refill = time.monotonic()
        self._lock = asyncio.Lock()
        self._rejected_total = 0
        self._accepted_total = 0

    async def acquire(self) -> bool:
        """
        Attempt to acquire a token. Returns True if admitted, False if rejected.
        Non-blocking -- callers should immediately return 503 on False.
        """
        async with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_refill
            # Refill tokens proportional to elapsed time, capped at burst
            self._tokens = min(self._burst, self._tokens + elapsed * self._rate)
            self._last_refill = now

            if self._tokens >= 1.0:
                self._tokens -= 1.0
                self._accepted_total += 1
                return True

            self._rejected_total += 1
            return False

    @property
    def stats(self) -> dict:
        """Return admission statistics for observability."""
        return {
            "accepted": self._accepted_total,
            "rejected": self._rejected_total,
            "current_tokens": round(self._tokens, 2),
            "rate_per_second": self._rate,
            "burst_size": self._burst,
        }

    def update_rate(self, new_rate: float, new_burst: Optional[float] = None) -> None:
        """Dynamically adjust rate and burst at runtime."""
        self._rate = new_rate
        if new_burst is not None:
            self._burst = new_burst
        logger.info(
            "AdmissionGate rate updated",
            extra={"new_rate": new_rate, "new_burst": new_burst or self._burst},
        )


# Module-level singleton -- shared across all Gunicorn workers via uvicorn event loop
_global_gate: Optional[TokenBucketAdmission] = None


def get_global_gate() -> TokenBucketAdmission:
    """
    Return the module-level singleton gate.
    Created lazily on first call (safe for Gunicorn --preload since
    asyncio.Lock is created inside the worker's event loop, not at fork time).
    """
    global _global_gate
    if _global_gate is None:
        rate = float(os.getenv("ADMISSION_RATE_PER_SECOND", "3000"))
        burst = float(os.getenv("ADMISSION_BURST_SIZE", "500"))
        _global_gate = TokenBucketAdmission(rate=rate, burst=burst)
        logger.info(
            "AdmissionGate initialized",
            extra={"rate": rate, "burst": burst},
        )
    return _global_gate
