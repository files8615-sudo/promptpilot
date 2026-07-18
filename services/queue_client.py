from __future__ import annotations

import asyncio
import os
from uuid import uuid4
from abc import ABC, abstractmethod
from typing import Iterable, Optional

from shared_state import get_queue_redis_client, redis_call


from config.settings import get_settings

LEASE_TTL_SECONDS = get_settings().v2_queue_lease_ttl_seconds


def inflight_queue_key(queue_key: str) -> str:
    return f"{queue_key}:inflight"


def dead_letter_queue_key(queue_key: str) -> str:
    return f"{queue_key}:dlq"


def _lease_receipt(lease_token: str) -> str:
    return str(lease_token).split("|", 1)[0]


def inflight_lease_key(queue_key: str, lease_token: str) -> str:
    return f"{inflight_queue_key(queue_key)}:lease:{_lease_receipt(lease_token)}"


_RESERVE_JOB_LUA = """
local source = KEYS[1]
local inflight = KEYS[2]
local lease_key = KEYS[3]
local receipt = ARGV[1]
local lease_ttl = tonumber(ARGV[2])

local raw = redis.call('RPOP', source)
if not raw then
    return nil
end

local entry = receipt .. '|' .. raw
redis.call('LPUSH', inflight, entry)
redis.call('SET', lease_key, '1', 'EX', lease_ttl)
return entry
"""


class QueueClient(ABC):
    @abstractmethod
    async def push(self, key: str, value: str) -> Optional[int]:
        raise NotImplementedError

    @abstractmethod
    async def pop(self, key: str | Iterable[str], timeout: float = 0.0):
        raise NotImplementedError

    @abstractmethod
    async def publish(self, channel: str, value: str) -> Optional[int]:
        raise NotImplementedError

    @abstractmethod
    async def reserve(self, key: str | Iterable[str], timeout: float = 0.0):
        raise NotImplementedError

    @abstractmethod
    async def ack(self, queue_key: str, lease_token: str) -> bool:
        raise NotImplementedError

    @abstractmethod
    async def recover_inflight(self, keys: Iterable[str], max_messages_per_queue: int = 1000) -> int:
        raise NotImplementedError

    @abstractmethod
    async def renew_lease(self, queue_key: str, lease_token: str) -> bool:
        raise NotImplementedError

    @abstractmethod
    async def recover_expired_inflight(self, keys: Iterable[str], max_messages_per_queue: int = 1000) -> int:
        raise NotImplementedError


class RedisQueueClient(QueueClient):
    async def push(self, key: str, value: str) -> Optional[int]:
        client = get_queue_redis_client()
        if not client:
            return None
        return await redis_call("queue", lambda: client.lpush(key, value), timeout_seconds=0.35, fallback=None)

    async def pop(self, key: str | Iterable[str], timeout: float = 0.0):
        client = get_queue_redis_client()
        if not client:
            return None

        if isinstance(key, str):
            if timeout and timeout > 0:
                return await redis_call(
                    "queue",
                    lambda: client.brpop([key], timeout=timeout),
                    timeout_seconds=max(0.35, timeout + 0.1),
                    fallback=None,
                )
            value = await redis_call("queue", lambda: client.rpop(key), timeout_seconds=0.35, fallback=None)
            if value is None:
                return None
            return (key, value)

        keys = list(key)
        if timeout and timeout > 0:
            return await redis_call(
                "queue",
                lambda: client.brpop(keys, timeout=timeout),
                timeout_seconds=max(0.35, timeout + 0.1),
                fallback=None,
            )

        for queue_key in keys:
            value = await redis_call("queue", lambda qk=queue_key: client.rpop(qk), timeout_seconds=0.35, fallback=None)
            if value is not None:
                return (queue_key, value)
        return None

    async def publish(self, channel: str, value: str) -> Optional[int]:
        client = get_queue_redis_client()
        if not client:
            return None
        return await redis_call("queue", lambda: client.publish(channel, value), timeout_seconds=0.35, fallback=None)

    async def reserve(self, key: str | Iterable[str], timeout: float = 0.0):
        client = get_queue_redis_client()
        if not client:
            return None

        keys = [key] if isinstance(key, str) else list(key)
        if not keys:
            return None

        deadline = asyncio.get_running_loop().time() + max(0.0, timeout)
        while True:
            for queue_key in keys:
                inflight_key = inflight_queue_key(queue_key)
                receipt = uuid4().hex
                lua_entry = await redis_call(
                    "queue",
                    lambda qk=queue_key, ik=inflight_key, rcpt=receipt: client.eval(
                        _RESERVE_JOB_LUA,
                        3,
                        qk,
                        ik,
                        inflight_lease_key(qk, f"{rcpt}|placeholder"),
                        rcpt,
                        LEASE_TTL_SECONDS,
                    ),
                    timeout_seconds=0.35,
                    fallback=None,
                )

                if lua_entry:
                    lease_token = str(lua_entry)
                    _, raw = lease_token.split("|", 1)
                    return queue_key, raw, lease_token

                # Fallback for environments where EVAL is unavailable.
                raw = await redis_call("queue", lambda qk=queue_key: client.rpop(qk), timeout_seconds=0.35, fallback=None)
                if raw is not None:
                    lease_token = f"{receipt}|{raw}"
                    await redis_call(
                        "queue",
                        lambda ik=inflight_key, lt=lease_token: client.lpush(ik, lt),
                        timeout_seconds=0.35,
                        fallback=None,
                    )
                    await redis_call(
                        "queue",
                        lambda qk=queue_key, lt=lease_token: client.set(
                            inflight_lease_key(qk, lt),
                            "1",
                            ex=LEASE_TTL_SECONDS,
                        ),
                        timeout_seconds=0.35,
                        fallback=None,
                    )
                    return queue_key, raw, lease_token

            if timeout <= 0:
                return None
            if asyncio.get_running_loop().time() >= deadline:
                return None
            await asyncio.sleep(0.05)

    async def ack(self, queue_key: str, lease_token: str) -> bool:
        client = get_queue_redis_client()
        if not client:
            return False
        inflight_key = inflight_queue_key(queue_key)
        removed = await redis_call(
            "queue",
            lambda: client.lrem(inflight_key, 1, lease_token),
            timeout_seconds=0.35,
            fallback=0,
        )
        await redis_call(
            "queue",
            lambda: client.delete(inflight_lease_key(queue_key, lease_token)),
            timeout_seconds=0.35,
            fallback=None,
        )
        return int(removed or 0) > 0

    async def recover_inflight(self, keys: Iterable[str], max_messages_per_queue: int = 1000) -> int:
        client = get_queue_redis_client()
        if not client:
            return 0

        recovered = 0
        for queue_key in keys:
            inflight_key = inflight_queue_key(queue_key)
            for _ in range(max(0, max_messages_per_queue)):
                lease_token = await redis_call(
                    "queue",
                    lambda ik=inflight_key: client.rpop(ik),
                    timeout_seconds=0.35,
                    fallback=None,
                )
                if not lease_token:
                    break
                raw = str(lease_token).split("|", 1)[1] if "|" in str(lease_token) else str(lease_token)
                await redis_call(
                    "queue",
                    lambda qk=queue_key, value=raw: client.lpush(qk, value),
                    timeout_seconds=0.35,
                    fallback=None,
                )
                await redis_call(
                    "queue",
                    lambda qk=queue_key, lt=str(lease_token): client.delete(inflight_lease_key(qk, lt)),
                    timeout_seconds=0.35,
                    fallback=None,
                )
                recovered += 1
        return recovered

    async def renew_lease(self, queue_key: str, lease_token: str) -> bool:
        client = get_queue_redis_client()
        if not client:
            return False
        refreshed = await redis_call(
            "queue",
            lambda: client.expire(inflight_lease_key(queue_key, lease_token), LEASE_TTL_SECONDS),
            timeout_seconds=0.35,
            fallback=False,
        )
        return bool(refreshed)

    async def recover_expired_inflight(self, keys: Iterable[str], max_messages_per_queue: int = 1000) -> int:
        client = get_queue_redis_client()
        if not client:
            return 0

        recovered = 0
        for queue_key in keys:
            inflight_key = inflight_queue_key(queue_key)
            lease_tokens = await redis_call(
                "queue",
                lambda ik=inflight_key: client.lrange(ik, 0, -1),
                timeout_seconds=0.35,
                fallback=[],
            )

            if not lease_tokens:
                continue

            processed = 0
            for lease_token in lease_tokens:
                if processed >= max(0, max_messages_per_queue):
                    break
                lease_token = str(lease_token)
                lease_exists = await redis_call(
                    "queue",
                    lambda qk=queue_key, lt=lease_token: client.get(inflight_lease_key(qk, lt)),
                    timeout_seconds=0.35,
                    fallback=None,
                )
                if lease_exists:
                    continue

                raw = lease_token.split("|", 1)[1] if "|" in lease_token else lease_token
                removed = await redis_call(
                    "queue",
                    lambda ik=inflight_key, lt=lease_token: client.lrem(ik, 1, lt),
                    timeout_seconds=0.35,
                    fallback=0,
                )
                if int(removed or 0) <= 0:
                    continue

                await redis_call(
                    "queue",
                    lambda qk=queue_key, value=raw: client.lpush(qk, value),
                    timeout_seconds=0.35,
                    fallback=None,
                )
                recovered += 1
                processed += 1

        return recovered


_queue_client_override: QueueClient | None = None


def get_queue_client() -> QueueClient:
    if _queue_client_override is not None:
        return _queue_client_override
    return RedisQueueClient()


def set_queue_client_for_testing(client: QueueClient | None) -> None:
    global _queue_client_override
    _queue_client_override = client
