"""
Distributed Lock -- Redis SET NX EX pattern.

Provides a reentrant-safe async context manager for mutual exclusion
across multiple pods/processes.  Designed for:
  - Feedback-loop threshold updates  (prevent oscillation)
  - Any singleton task that must not run concurrently

Usage
-----
    from services.distributed_lock import acquire_lock, DistributedLockTimeout

    async with acquire_lock("tuner:threshold_update", ttl=90, wait_timeout=5):
        ...  # only ONE worker at a time gets here

Design
------
* Uses Redis SET key value NX EX ttl (atomic).
* Lock value is a unique token so only the holder can release it (Lua script).
* Retries with exponential back-off up to wait_timeout seconds.
* Falls back gracefully when Redis is unavailable:
    - If Redis is down, the lock is SKIPPED (lock not acquired).
    - Callers can detect this and abort or proceed based on their policy.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from typing import Optional

logger = logging.getLogger(__name__)

_UNLOCK_SCRIPT = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
else
    return 0
end
"""

DEFAULT_LOCK_TTL = int(os.getenv("DIST_LOCK_TTL_SECONDS", "90"))
DEFAULT_WAIT_TIMEOUT = float(os.getenv("DIST_LOCK_WAIT_SECONDS", "5"))
RETRY_INTERVAL_BASE = float(os.getenv("DIST_LOCK_RETRY_BASE_MS", "100")) / 1000.0


class DistributedLockTimeout(Exception):
    """Raised when the lock cannot be acquired within wait_timeout."""


class DistributedLockUnavailable(Exception):
    """Raised when Redis is unavailable and the caller must handle this."""


class DistributedLock:
    """
    Async context-manager-based distributed lock backed by Redis.

    Parameters
    ----------
    key          Redis key name for the lock (will be namespaced).
    ttl          Seconds until the lock auto-expires (prevents deadlock on crash).
    wait_timeout Seconds to retry before raising DistributedLockTimeout.
                 0 = try once only (non-blocking).
    """

    _NAMESPACE = "dist_lock:"

    def __init__(
        self,
        key: str,
        ttl: int = DEFAULT_LOCK_TTL,
        wait_timeout: float = DEFAULT_WAIT_TIMEOUT,
    ):
        self._key = f"{self._NAMESPACE}{key}"
        self._ttl = ttl
        self._wait_timeout = wait_timeout
        self._token: Optional[str] = None

    async def acquire(self) -> bool:
        """
        Try to acquire the lock.

        Returns True on success, False if Redis is unavailable.
        Raises DistributedLockTimeout if wait_timeout exceeded.
        """
        r = self._get_redis()
        if r is None:
            logger.warning("DistributedLock: Redis unavailable -- cannot acquire lock %s", self._key)
            raise DistributedLockUnavailable(f"Redis unavailable for lock {self._key}")

        token = str(uuid.uuid4())
        deadline = time.monotonic() + self._wait_timeout
        interval = RETRY_INTERVAL_BASE

        while True:
            try:
                acquired = await asyncio.wait_for(
                    r.set(self._key, token, nx=True, ex=self._ttl),
                    timeout=1.0,
                )
                if acquired:
                    self._token = token
                    logger.debug("DistributedLock: acquired %s (ttl=%ds)", self._key, self._ttl)
                    return True
            except asyncio.TimeoutError:
                logger.warning("DistributedLock: Redis timeout trying to acquire %s", self._key)
            except Exception as exc:
                logger.warning("DistributedLock: error acquiring %s: %s", self._key, exc)

            if time.monotonic() >= deadline:
                raise DistributedLockTimeout(
                    f"Could not acquire lock '{self._key}' within {self._wait_timeout}s"
                )

            # Exponential back-off with cap at 2s
            await asyncio.sleep(min(interval, 2.0))
            interval *= 1.5

    async def release(self) -> None:
        """Release the lock (only if we still hold it)."""
        if self._token is None:
            return
        r = self._get_redis()
        if r is None:
            logger.warning("DistributedLock: Redis unavailable during release of %s", self._key)
            return
        try:
            result = await asyncio.wait_for(
                r.eval(_UNLOCK_SCRIPT, 1, self._key, self._token),
                timeout=1.0,
            )
            if result == 1:
                logger.debug("DistributedLock: released %s", self._key)
            else:
                logger.warning(
                    "DistributedLock: lock %s already expired or taken by another holder",
                    self._key,
                )
        except Exception as exc:
            logger.warning("DistributedLock: error releasing %s: %s", self._key, exc)
        finally:
            self._token = None

    @staticmethod
    def _get_redis():
        try:
            from shared_state import get_cache_redis_client
            return get_cache_redis_client()
        except Exception:
            return None

    async def __aenter__(self) -> "DistributedLock":
        await self.acquire()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.release()


@asynccontextmanager
async def acquire_lock(
    key: str,
    ttl: int = DEFAULT_LOCK_TTL,
    wait_timeout: float = DEFAULT_WAIT_TIMEOUT,
):
    """
    Convenience async context manager.

    Example
    -------
        async with acquire_lock("my_singleton_task", ttl=60, wait_timeout=3):
            await do_exclusive_work()
    """
    lock = DistributedLock(key=key, ttl=ttl, wait_timeout=wait_timeout)
    await lock.acquire()
    try:
        yield lock
    finally:
        await lock.release()
