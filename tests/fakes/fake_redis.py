from __future__ import annotations

import asyncio
from collections import deque
from typing import Iterable
from uuid import uuid4

from services.queue_client import LEASE_TTL_SECONDS, QueueClient, inflight_lease_key, inflight_queue_key


class FakeRedis:
    def __init__(self):
        self.kv: dict[str, str] = {}
        self.queues: dict[str, deque[str]] = {}
        self.expiry: dict[str, int] = {}
        self._seq: dict[str, int] = {}
        self._queue_changed = asyncio.Condition()
        self._pubsub_channels: dict[str, list[asyncio.Queue]] = {}
        self.sets: dict[str, set[str]] = {}
        self.sorted_sets: dict[str, dict[str, float]] = {}

    def pipeline(self, transaction=False):
        return FakePipeline(self)

    async def xread(self, streams: dict, count: int = None, block: int = None):
        """
        Fake implementation of Redis XREAD for testing SSE streams.
        Returns any stored stream events; if none exist, returns empty list
        after sleeping if block is provided.
        """
        results = []
        has_matching = False
        for stream_key, last_id in streams.items():
            stream_key_str = stream_key if isinstance(stream_key, str) else stream_key.decode()
            events_key = f"_xstream:{stream_key_str}"
            raw_events = self.queues.get(events_key, [])
            matching = [
                (entry["id"].encode(), entry["data"])
                for entry in raw_events
                if entry["id"] > (last_id if isinstance(last_id, str) else last_id.decode())
            ]
            if count is not None:
                matching = matching[:count]
            if matching:
                results.append([stream_key if isinstance(stream_key, bytes) else stream_key.encode(), matching])
                has_matching = True
        
        # Prevent tight loops in ASGI tests: yield control if we're supposed to block
        if not has_matching and block is not None and block > 0:
            await asyncio.sleep(min(block / 1000.0, 0.1))
            
        return results

    async def xadd(self, stream_key: str, fields: dict, maxlen: int = None):
        """Fake implementation of Redis XADD."""
        import time as _time
        entry_id = f"{int(_time.time() * 1000)}-0"
        events_key = f"_xstream:{stream_key}"
        q = self.queues.setdefault(events_key, [])
        q.append({"id": entry_id, "data": fields})
        if maxlen is not None and len(q) > maxlen:
            self.queues[events_key] = q[-maxlen:]
        return entry_id.encode()

    async def ttl(self, key: str):
        if key not in self.expiry:
            return -1
        return self.expiry[key]

    async def setex(self, key: str, ttl: int, value: str):
        return await self.set(key, value, ex=ttl)

    async def sadd(self, key: str, value: str):
        s = self.sets.setdefault(key, set())
        s.add(str(value))
        return 1

    async def srem(self, key: str, value: str):
        s = self.sets.get(key)
        if s and str(value) in s:
            s.remove(str(value))
            return 1
        return 0

    async def smembers(self, key: str):
        s = self.sets.get(key, set())
        return list(s)

    async def zadd(self, key: str, mapping: dict[str, float]):
        z = self.sorted_sets.setdefault(key, {})
        for member, score in mapping.items():
            z[str(member)] = float(score)
        return len(mapping)

    async def zremrangebyscore(self, key: str, min_score, max_score):
        z = self.sorted_sets.get(key)
        if not z:
            return 0
        to_remove = [m for m, s in z.items() if float(min_score) <= s <= float(max_score)]
        for m in to_remove:
            del z[m]
        return len(to_remove)

    def _resolve_range(self, start: int, end: int, length: int) -> tuple[int, int]:
        s = start if start >= 0 else length + start
        e = end if end >= 0 else length + end
        s = max(0, s)
        e = min(length - 1, e)
        return s, e

    async def zremrangebyrank(self, key: str, start: int, end: int):
        z = self.sorted_sets.get(key)
        if not z:
            return 0
        sorted_members = sorted(z.items(), key=lambda x: (x[1], x[0]))
        arr_len = len(sorted_members)
        
        s, e = self._resolve_range(start, end, arr_len)
        if s > e or s >= arr_len:
            return 0
            
        removed_count = 0
        to_delete = [sorted_members[i][0] for i in range(s, e + 1)]
        for member in to_delete:
            if member in z:
                del z[member]
                removed_count += 1
        return removed_count

    async def zrevrange(self, key: str, start: int, end: int, withscores: bool = False):
        z = self.sorted_sets.get(key)
        if not z:
            return []
        sorted_members = sorted(z.items(), key=lambda x: (x[1], x[0]), reverse=True)
        arr_len = len(sorted_members)
        
        s, e = self._resolve_range(start, end, arr_len)
        if s > e or s >= arr_len:
            return []
            
        slice_members = sorted_members[s : e + 1]
        if withscores:
            return [(m.encode(), s) for m, s in slice_members]
        else:
            return [m.encode() for m, s in slice_members]

    async def zrange(self, key: str, start: int, end: int, desc: bool = False, withscores: bool = False):
        z = self.sorted_sets.get(key)
        if not z:
            return []
        sorted_members = sorted(z.items(), key=lambda x: (x[1], x[0]), reverse=desc)
        arr_len = len(sorted_members)
        
        s, e = self._resolve_range(start, end, arr_len)
        if s > e or s >= arr_len:
            return []
            
        slice_members = sorted_members[s : e + 1]
        if withscores:
            return [(m.encode(), s) for m, s in slice_members]
        else:
            return [m.encode() for m, s in slice_members]

    async def zrangebyscore(self, key: str, min, max, start=None, num=None, withscores=False):
        z = self.sorted_sets.get(key)
        if not z:
            return []
            
        def convert_bound(val, default):
            if val == "-inf":
                return float("-inf")
            if val == "+inf":
                return float("inf")
            try:
                return float(val)
            except (ValueError, TypeError):
                return default

        min_val = convert_bound(min, float("-inf"))
        max_val = convert_bound(max, float("inf"))
        
        filtered = [(m, s) for m, s in z.items() if min_val <= s <= max_val]
        sorted_items = sorted(filtered, key=lambda x: (x[1], x[0]))
        
        if start is not None and num is not None:
            sorted_items = sorted_items[start : start + num]
            
        if withscores:
            return [(m.encode(), s) for m, s in sorted_items]
        else:
            return [m.encode() for m, s in sorted_items]

    async def zrem(self, key: str, *members: str):
        z = self.sorted_sets.get(key)
        if not z:
            return 0
        removed = 0
        for m in members:
            m_str = str(m)
            if m_str in z:
                del z[m_str]
                removed += 1
        return removed

    async def eval(self, script: str, numkeys: int, *args):
        """Minimal Lua script emulation for task_store append_job_event."""
        # The append-event Lua script does: RPUSH key, EXPIRE, LTRIM, RPUSH legacy, EXPIRE, LTRIM, PUBLISH
        if numkeys >= 3 and len(args) >= numkeys + 3:
            key = args[0]
            legacy_key = args[1]
            channel = args[2]
            ttl = int(args[numkeys])
            max_len = int(args[numkeys + 1])
            raw_event = args[numkeys + 2]

            await self.rpush(key, raw_event)
            await self.expire(key, ttl)
            await self.ltrim(key, -max_len, -1)
            await self.rpush(legacy_key, raw_event)
            await self.expire(legacy_key, ttl)
            await self.ltrim(legacy_key, -max_len, -1)
            await self.publish(channel, raw_event)
            return 1
        return 0

    async def decr(self, key: str):
        value = int(self.kv.get(key, "0")) - 1
        self.kv[key] = str(value)
        return value

    async def get(self, key: str):
        return self.kv.get(key)

    async def set(self, key: str, value, ex=None, nx=False):
        if nx and key in self.kv:
            return False
        self.kv[key] = str(value)
        if ex is not None:
            self.expiry[key] = int(ex)
        return True

    async def incr(self, key: str):
        value = int(self.kv.get(key, "0")) + 1
        self.kv[key] = str(value)
        self._seq[key] = value
        return value

    async def delete(self, *keys: str):
        for key in keys:
            self.kv.pop(key, None)
            self.queues.pop(key, None)
            self.expiry.pop(key, None)
            self.sets.pop(key, None)
            self.sorted_sets.pop(key, None)
        return len(keys)

    async def keys(self, pattern: str = "*"):
        import fnmatch
        all_keys = set(self.kv.keys()) | set(self.queues.keys()) | set(self.sets.keys()) | set(self.sorted_sets.keys()) | set(self.expiry.keys())
        matched = [k for k in all_keys if fnmatch.fnmatch(k, pattern)]
        return [k.encode() for k in matched]

    async def expire(self, key: str, ttl: int, nx: bool = False):
        if nx and key in self.expiry:
            return False
        self.expiry[key] = int(ttl)
        return True

    async def lpush(self, key: str, value: str):
        async with self._queue_changed:
            q = self.queues.setdefault(key, deque())
            q.appendleft(value)
            self._queue_changed.notify_all()
            return len(q)

    async def rpush(self, key: str, value: str):
        q = self.queues.setdefault(key, deque())
        q.append(value)
        return len(q)

    async def rpop(self, key: str):
        q = self.queues.get(key)
        if not q:
            return None
        return q.pop() if q else None

    async def llen(self, key: str):
        q = self.queues.get(key)
        return len(q) if q else 0

    async def lrange(self, key: str, start: int, end: int):
        q = self.queues.get(key)
        if not q:
            return []
        arr = list(q)
        if end == -1:
            end = len(arr) - 1
        return arr[start : end + 1]

    async def ltrim(self, key: str, start: int, end: int):
        q = self.queues.get(key)
        if not q:
            return True
        arr = list(q)
        if end == -1:
            end = len(arr) - 1
        self.queues[key] = deque(arr[start : end + 1])
        return True

    async def lrem(self, key: str, count: int, value: str):
        q = self.queues.get(key)
        if not q:
            return 0

        arr = list(q)
        removed = 0

        if count >= 0:
            limit = count if count > 0 else len(arr)
            kept = []
            for item in arr:
                if item == value and removed < limit:
                    removed += 1
                    continue
                kept.append(item)
        else:
            limit = -count
            kept_reversed = []
            for item in reversed(arr):
                if item == value and removed < limit:
                    removed += 1
                    continue
                kept_reversed.append(item)
            kept = list(reversed(kept_reversed))

        self.queues[key] = deque(kept)
        return removed

    async def zcard(self, key: str):
        z = self.sorted_sets.get(key)
        return len(z) if z else 0

    async def brpop(self, keys: Iterable[str], timeout: float = 0):
        keys = list(keys)

        def _try_pop():
            for k in keys:
                q = self.queues.get(k)
                if q:
                    return (k, q.pop())
            return None

        item = _try_pop()
        if item is not None:
            return item

        if timeout <= 0:
            return None

        async with self._queue_changed:
            try:
                await asyncio.wait_for(self._queue_changed.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                return None

        return _try_pop()

    async def publish(self, channel: str, value: str):
        subscribers = self._pubsub_channels.get(channel, [])
        for queue in subscribers:
            queue.put_nowait({"type": "message", "data": value, "channel": channel})
        return len(subscribers)

    def pubsub(self):
        return _FakePubSub(self)


class _FakePubSub:
    def __init__(self, redis: FakeRedis):
        self._redis = redis
        self._queue: asyncio.Queue = asyncio.Queue()
        self._channels: set[str] = set()

    async def subscribe(self, *channels: str):
        for channel in channels:
            self._channels.add(channel)
            self._redis._pubsub_channels.setdefault(channel, []).append(self._queue)

    async def get_message(self, ignore_subscribe_messages=True, timeout=0.0):
        try:
            if timeout and timeout > 0:
                return await asyncio.wait_for(self._queue.get(), timeout=timeout)
            return self._queue.get_nowait()
        except (asyncio.TimeoutError, asyncio.QueueEmpty):
            return None

    async def unsubscribe(self, *channels: str):
        channels = channels or tuple(self._channels)
        for channel in channels:
            self._channels.discard(channel)
            queues = self._redis._pubsub_channels.get(channel, [])
            self._redis._pubsub_channels[channel] = [q for q in queues if q is not self._queue]

    async def close(self):
        await self.unsubscribe(*tuple(self._channels))


class FakeQueueClient(QueueClient):
    def __init__(self, redis: FakeRedis):
        self.redis = redis

    async def push(self, key: str, value: str):
        return await self.redis.lpush(key, value)

    async def pop(self, key: str | Iterable[str], timeout: float = 0.0):
        if isinstance(key, str):
            if timeout and timeout > 0:
                return await self.redis.brpop([key], timeout=timeout)
            value = await self.redis.rpop(key)
            if value is None:
                return None
            return (key, value)

        keys = list(key)
        if timeout and timeout > 0:
            return await self.redis.brpop(keys, timeout=timeout)
        for queue_key in keys:
            value = await self.redis.rpop(queue_key)
            if value is not None:
                return (queue_key, value)
        return None

    async def publish(self, channel: str, value: str):
        return await self.redis.publish(channel, value)

    async def reserve(self, key: str | Iterable[str], timeout: float = 0.0):
        keys = [key] if isinstance(key, str) else list(key)
        deadline = asyncio.get_running_loop().time() + max(0.0, timeout)

        while True:
            for queue_key in keys:
                raw = await self.redis.rpop(queue_key)
                if raw is None:
                    continue
                lease_token = f"{uuid4().hex}|{raw}"
                await self.redis.lpush(inflight_queue_key(queue_key), lease_token)
                await self.redis.set(inflight_lease_key(queue_key, lease_token), "1", ex=LEASE_TTL_SECONDS)
                return queue_key, raw, lease_token

            if timeout <= 0:
                return None
            if asyncio.get_running_loop().time() >= deadline:
                return None
            await asyncio.sleep(0.01)

    async def ack(self, queue_key: str, lease_token: str) -> bool:
        removed = await self.redis.lrem(inflight_queue_key(queue_key), 1, lease_token)
        await self.redis.delete(inflight_lease_key(queue_key, lease_token))
        return int(removed or 0) > 0

    async def recover_inflight(self, keys: Iterable[str], max_messages_per_queue: int = 1000) -> int:
        recovered = 0
        for queue_key in keys:
            inflight_key = inflight_queue_key(queue_key)
            for _ in range(max(0, max_messages_per_queue)):
                lease_token = await self.redis.rpop(inflight_key)
                if not lease_token:
                    break
                raw = str(lease_token).split("|", 1)[1] if "|" in str(lease_token) else str(lease_token)
                await self.redis.lpush(queue_key, raw)
                await self.redis.delete(inflight_lease_key(queue_key, str(lease_token)))
                recovered += 1
        return recovered

    async def renew_lease(self, queue_key: str, lease_token: str) -> bool:
        return bool(await self.redis.expire(inflight_lease_key(queue_key, lease_token), LEASE_TTL_SECONDS))

    async def recover_expired_inflight(self, keys: Iterable[str], max_messages_per_queue: int = 1000) -> int:
        recovered = 0
        for queue_key in keys:
            inflight_key = inflight_queue_key(queue_key)
            lease_tokens = await self.redis.lrange(inflight_key, 0, -1)
            processed = 0
            for lease_token in lease_tokens:
                if processed >= max(0, max_messages_per_queue):
                    break
                lease_token = str(lease_token)
                if await self.redis.get(inflight_lease_key(queue_key, lease_token)):
                    continue
                removed = await self.redis.lrem(inflight_key, 1, lease_token)
                if int(removed or 0) <= 0:
                    continue
                raw = lease_token.split("|", 1)[1] if "|" in lease_token else lease_token
                await self.redis.lpush(queue_key, raw)
                recovered += 1
                processed += 1
        return recovered


class FakePipeline:
    def __init__(self, redis: FakeRedis):
        self._redis = redis
        self._commands = []

    def get(self, key: str):
        self._commands.append(("get", (key,)))
        return self

    def set(self, key: str, value, ex=None, nx=False):
        self._commands.append(("set", (key, value, ex, nx)))
        return self

    def setex(self, key: str, ttl: int, value: str):
        self._commands.append(("setex", (key, ttl, value)))
        return self

    def incr(self, key: str):
        self._commands.append(("incr", (key,)))
        return self

    def delete(self, key: str):
        self._commands.append(("delete", (key,)))
        return self

    def expire(self, key: str, ttl: int, nx: bool = False):
        self._commands.append(("expire", (key, ttl, nx)))
        return self

    def sadd(self, key: str, value: str):
        self._commands.append(("sadd", (key, value)))
        return self

    def srem(self, key: str, value: str):
        self._commands.append(("srem", (key, value)))
        return self

    def zremrangebyscore(self, key: str, min_score, max_score):
        self._commands.append(("zremrangebyscore", (key, min_score, max_score)))
        return self

    def zremrangebyrank(self, key: str, start: int, end: int):
        self._commands.append(("zremrangebyrank", (key, start, end)))
        return self

    def zrem(self, key: str, *members: str):
        self._commands.append(("zrem", (key, *members)))
        return self

    def zadd(self, key: str, mapping: dict[str, float]):
        self._commands.append(("zadd", (key, mapping)))
        return self

    def zcard(self, key: str):
        self._commands.append(("zcard", (key,)))
        return self

    def lpush(self, key: str, value: str):
        self._commands.append(("lpush", (key, value)))
        return self

    def ltrim(self, key: str, start: int, end: int):
        self._commands.append(("ltrim", (key, start, end)))
        return self

    async def execute(self):
        results = []
        for cmd_type, args in self._commands:
            if cmd_type == "get":
                results.append(await self._redis.get(*args))
            elif cmd_type == "set":
                results.append(await self._redis.set(*args))
            elif cmd_type == "setex":
                results.append(await self._redis.setex(*args))
            elif cmd_type == "incr":
                results.append(await self._redis.incr(*args))
            elif cmd_type == "delete":
                results.append(await self._redis.delete(*args))
            elif cmd_type == "expire":
                results.append(await self._redis.expire(*args))
            elif cmd_type == "sadd":
                results.append(await self._redis.sadd(*args))
            elif cmd_type == "srem":
                results.append(await self._redis.srem(*args))
            elif cmd_type == "zremrangebyscore":
                results.append(await self._redis.zremrangebyscore(*args))
            elif cmd_type == "zremrangebyrank":
                results.append(await self._redis.zremrangebyrank(*args))
            elif cmd_type == "zrem":
                results.append(await self._redis.zrem(*args))
            elif cmd_type == "zadd":
                results.append(await self._redis.zadd(*args))
            elif cmd_type == "zcard":
                results.append(await self._redis.zcard(*args))
            elif cmd_type == "lpush":
                results.append(await self._redis.lpush(*args))
            elif cmd_type == "ltrim":
                results.append(await self._redis.ltrim(*args))
            else:
                raise ValueError(f"Unknown fake pipeline command: {cmd_type}")
        return results

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        pass
