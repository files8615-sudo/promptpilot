"""
LeaderElection: Redis SET NX PX-based distributed leader election.
Used for active-active runtime coordination to ensure single-writer semantics
for critical operations (policy compilation, cross-region state sync).
"""
import asyncio
import logging
import os
import time
import uuid
from typing import Optional

logger = logging.getLogger(__name__)


class LeaderElector:
    """
    Distributed leader election using atomic Redis SET NX PX.

    Correctness guarantees:
    - Acquire uses SET NX (atomic): only one instance can hold the key
    - Renew uses a Lua CAS script: only the current holder can extend the TTL
    - Release uses a Lua DEL-if-match script: prevents another holder's key deletion
    - TTL-based auto-expiry: prevents deadlocks if the leader crashes

    Usage::

        elector = LeaderElector(key="policy-compiler", ttl_ms=5000)
        if await elector.acquire():
            asyncio.create_task(elector.keep_alive())
            try:
                # Do leader-only work
                ...
            finally:
                await elector.release()
    """

    def __init__(
        self,
        key: str,
        ttl_ms: int = 5000,
        instance_id: Optional[str] = None,
        redis_client=None,
    ):
        self.key = f"leader:{key}"
        self.ttl_ms = ttl_ms
        self.instance_id = instance_id or str(uuid.uuid4())
        self._redis = redis_client
        self._is_leader = False

    async def _get_redis(self):
        if self._redis is not None:
            return self._redis
        try:
            import redis.asyncio as aioredis
            url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
            self._redis = aioredis.from_url(url, decode_responses=True)
            return self._redis
        except Exception as exc:
            logger.error(f"LeaderElector: Cannot connect to Redis: {exc}")
            return None

    async def acquire(self) -> bool:
        """
        Try to acquire leadership via SET NX PX.
        Returns True if this instance is now the leader.
        """
        redis = await self._get_redis()
        if redis is None:
            # No Redis → single-node mode, always become leader
            self._is_leader = True
            return True

        try:
            acquired = await redis.set(
                self.key,
                self.instance_id,
                nx=True,     # Only set if not exists
                px=self.ttl_ms,  # Auto-expire (crash safety)
            )
            self._is_leader = bool(acquired)
            if self._is_leader:
                logger.info(f"Leader election: '{self.key}' acquired by {self.instance_id}")
            else:
                logger.debug(f"Leader election: '{self.key}' already held by another instance")
            return self._is_leader
        except Exception as exc:
            logger.error(f"LeaderElector.acquire failed: {exc}")
            return False

    async def renew(self) -> bool:
        """
        Renew the lease if this instance is still the recorded leader.
        Uses a Lua CAS script for atomic check-and-extend.
        """
        redis = await self._get_redis()
        if redis is None:
            return self._is_leader

        lua = """
        if redis.call('get', KEYS[1]) == ARGV[1] then
            return redis.call('pexpire', KEYS[1], ARGV[2])
        else
            return 0
        end
        """
        try:
            result = await redis.eval(lua, 1, self.key, self.instance_id, str(self.ttl_ms))
            if not result:
                self._is_leader = False
                logger.warning(f"LeaderElector: Lost leadership for '{self.key}'")
            return bool(result)
        except Exception as exc:
            logger.error(f"LeaderElector.renew failed: {exc}")
            return False

    async def release(self) -> None:
        """Release leadership on graceful shutdown."""
        redis = await self._get_redis()
        if redis is None:
            self._is_leader = False
            return

        lua = """
        if redis.call('get', KEYS[1]) == ARGV[1] then
            return redis.call('del', KEYS[1])
        else
            return 0
        end
        """
        try:
            await redis.eval(lua, 1, self.key, self.instance_id)
            self._is_leader = False
            logger.info(f"LeaderElector: Released '{self.key}'")
        except Exception as exc:
            logger.error(f"LeaderElector.release failed: {exc}")

    async def keep_alive(self) -> None:
        """
        Background task to renew the lease every 5.0 seconds.
        Cancel this task on shutdown.
        """
        interval_sec = 5.0
        while self._is_leader:
            await asyncio.sleep(interval_sec)
            if not await self.renew():
                logger.warning(f"LeaderElector: keep_alive loop ending for '{self.key}'")
                break

    @property
    def is_leader(self) -> bool:
        """True if this instance currently holds the leader lease."""
        return self._is_leader
