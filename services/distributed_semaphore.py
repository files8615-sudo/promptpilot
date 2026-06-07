"""Distributed Provider Semaphore backed by Redis token bucket with local fallback.

This skeleton provides a simple distributed semaphore using Redis counters.
If a Redis client is not available (None), the implementation falls back to an
in-process asyncio-based semaphore to allow unit testing without Redis.

API:
- acquire(timeout=None) -> bool
- release()
- set_quota(n)
- get_quota() -> int

Usage:
    sem = DistributedProviderSemaphore("openai", redis_client=get_redis_client(...), quota=50)
    if await sem.acquire(timeout=5):
        try:
            # call provider
        finally:
            await sem.release()

"""
from __future__ import annotations

import asyncio
import time
import logging
from typing import Optional

from services.redis_client_factory import RedisPurpose, get_redis_client

logger = logging.getLogger(__name__)


class DistributedProviderSemaphore:
    def __init__(self, provider_name: str, redis_client=None, quota: int = 50, redis_key: Optional[str] = None):
        self.provider_name = provider_name
        self.redis = redis_client
        self.quota = int(quota)
        self.redis_key = redis_key or f"semaphore:provider:{provider_name}"

        # Local fallback
        self._local_lock = asyncio.Lock()
        self._local_tokens = self.quota

    async def set_quota(self, n: int):
        self.quota = int(n)
        if self.redis:
            try:
                await self.redis.set(self.redis_key, self.quota)
            except Exception:
                logger.exception("Failed to set quota in Redis for %s", self.provider_name)
        else:
            async with self._local_lock:
                self._local_tokens = self.quota

    async def get_quota(self) -> int:
        if self.redis:
            try:
                v = await self.redis.get(self.redis_key)
                return int(v) if v is not None else self.quota
            except Exception:
                logger.exception("Failed to get quota from Redis for %s", self.provider_name)
                return self.quota
        else:
            async with self._local_lock:
                return self._local_tokens

    async def acquire(self, timeout: Optional[float] = None) -> bool:
        """Try to acquire a token within `timeout` seconds. Returns True if acquired."""
        deadline = time.time() + timeout if timeout is not None else None
        if self.redis:
            # Try in Redis with simple DECR/INCR
            while True:
                try:
                    cur = await self.redis.get(self.redis_key)
                    if cur is None:
                        # Initialize key
                        await self.redis.set(self.redis_key, self.quota)
                        cur = await self.redis.get(self.redis_key)
                    cur_v = int(cur)
                    if cur_v > 0:
                        new_v = await self.redis.decr(self.redis_key)
                        if new_v >= 0:
                            return True
                        else:
                            # Undo if negative
                            await self.redis.incr(self.redis_key)
                    # No tokens, wait
                except Exception:
                    logger.exception("Redis error in acquire for %s; falling back to local", self.provider_name)
                    # Fallback to local
                    return await self._acquire_local(deadline)

                if deadline is not None and time.time() > deadline:
                    return False
                await asyncio.sleep(0.05)
        else:
            return await self._acquire_local(deadline)

    async def _acquire_local(self, deadline: Optional[float]):
        while True:
            async with self._local_lock:
                if self._local_tokens > 0:
                    self._local_tokens -= 1
                    return True
            if deadline is not None and time.time() > deadline:
                return False
            await asyncio.sleep(0.02)

    async def release(self):
        if self.redis:
            try:
                await self.redis.incr(self.redis_key)
                return
            except Exception:
                logger.exception("Redis error on release for %s; falling back to local", self.provider_name)
        async with self._local_lock:
            self._local_tokens = min(self._local_tokens + 1, self.quota)

    # Convenience context manager
    async def __aenter__(self) -> "DistributedProviderSemaphore":
        got = await self.acquire()
        if not got:
            raise TimeoutError("Failed to acquire provider semaphore")
        return self

    async def __aexit__(self, exc_type, exc, tb):
        await self.release()
