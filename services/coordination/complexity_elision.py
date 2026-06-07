"""
services/coordination/complexity_elision.py: Zero-Config Complexity Elision Engine.
Enables running the entire hyperscale governance platform in-memory or on local setups
without external Redis clusters, NATS, or PostgreSQL advisory lock requirements.
"""
import os
import asyncio
import logging
import hashlib
from typing import Any, Dict, List, Optional, Union

logger = logging.getLogger(__name__)

def is_minimal_mode() -> bool:
    """Returns True if the system is running in minimal/elided developer mode."""
    return os.getenv("PLATFORM_MODE", "").lower() == "minimal"

class MockRedisPipeline:
    """Simulates redis-py transaction/pipeline execution in-memory."""
    def __init__(self, client):
        self.client = client
        self.commands = []

    def set(self, key: str, value: Any, ex: Optional[int] = None):
        self.commands.append(("set", (key, value, ex)))
        return self

    def get(self, key: str):
        self.commands.append(("get", (key,)))
        return self

    def delete(self, *keys: str):
        self.commands.append(("delete", keys))
        return self

    def hset(self, name: str, key: str = None, value: Any = None, mapping: Dict = None):
        self.commands.append(("hset", (name, key, value, mapping)))
        return self

    def hget(self, name: str, key: str):
        self.commands.append(("hget", (name, key)))
        return self

    async def execute(self) -> List[Any]:
        results = []
        for cmd, args in self.commands:
            method = getattr(self.client, cmd)
            if asyncio.iscoroutinefunction(method):
                res = await method(*args)
            else:
                res = method(*args)
            results.append(res)
        self.commands.clear()
        return results

class MockRedisClient:
    """
    High-fidelity asynchronous Redis client that operates entirely in-memory.
    Bypasses Redis socket connections under PLATFORM_MODE="minimal".
    """
    def __init__(self):
        self._store: Dict[str, Any] = {}
        self._hash_store: Dict[str, Dict[str, Any]] = {}
        self._set_store: Dict[str, set] = {}
        logger.info("ComplexityElision: In-memory mock Redis client initialized.")

    async def ping(self) -> bool:
        return True

    async def get(self, key: str) -> Optional[Union[str, bytes]]:
        val = self._store.get(key)
        if val is not None and not isinstance(val, (str, bytes)):
            return str(val).encode("utf-8")
        return val

    async def set(self, key: str, value: Any, ex: Optional[int] = None, px: Optional[int] = None, nx: bool = False) -> bool:
        if nx and key in self._store:
            return False
        self._store[key] = value
        return True

    async def delete(self, *keys: str) -> int:
        count = 0
        for k in keys:
            if k in self._store:
                del self._store[k]
                count += 1
            if k in self._hash_store:
                del self._hash_store[k]
                count += 1
            if k in self._set_store:
                del self._set_store[k]
                count += 1
        return count

    async def exists(self, key: str) -> int:
        return 1 if (key in self._store or key in self._hash_store or key in self._set_store) else 0

    async def hset(self, name: str, key: str = None, value: Any = None, mapping: Dict = None) -> int:
        if name not in self._hash_store:
            self._hash_store[name] = {}
        
        count = 0
        if mapping:
            for k, v in mapping.items():
                self._hash_store[name][k] = v
                count += 1
        elif key is not None:
            self._hash_store[name][key] = value
            count = 1
        return count

    async def hget(self, name: str, key: str) -> Optional[Any]:
        return self._hash_store.get(name, {}).get(key)

    async def hgetall(self, name: str) -> Dict[str, Any]:
        return self._hash_store.get(name, {})

    async def hdel(self, name: str, *keys: str) -> int:
        count = 0
        if name in self._hash_store:
            for k in keys:
                if k in self._hash_store[name]:
                    del self._hash_store[name][k]
                    count += 1
        return count

    async def sadd(self, name: str, *values: Any) -> int:
        if name not in self._set_store:
            self._set_store[name] = set()
        added = 0
        for v in values:
            if v not in self._set_store[name]:
                self._set_store[name].add(v)
                added += 1
        return added

    async def srem(self, name: str, *values: Any) -> int:
        removed = 0
        if name in self._set_store:
            for v in values:
                if v in self._set_store[name]:
                    self._set_store[name].remove(v)
                    removed += 1
        return removed

    async def sismember(self, name: str, value: Any) -> bool:
        return value in self._set_store.get(name, set())

    async def smembers(self, name: str) -> set:
        return self._set_store.get(name, set())

    async def keys(self, pattern: str = "*") -> List[str]:
        # Basic pattern support matching simple prefixes
        all_keys = list(self._store.keys()) + list(self._hash_store.keys()) + list(self._set_store.keys())
        if pattern == "*":
            return all_keys
        prefix = pattern.replace("*", "")
        return [k for k in all_keys if k.startswith(prefix)]

    def pipeline(self) -> MockRedisPipeline:
        return MockRedisPipeline(self)

    async def close(self):
        pass

# Global In-Memory Single-Process Locks
_memory_locks: Dict[str, asyncio.Lock] = {}
_memory_lock_counter: Dict[str, int] = {}

class MemoryLockContext:
    """Simulates an asynchronous lock context manager."""
    def __init__(self, key: str):
        self.key = key
        if key not in _memory_locks:
            _memory_locks[key] = asyncio.Lock()
            _memory_lock_counter[key] = 0
        self.lock = _memory_locks[key]

    async def __aenter__(self):
        _memory_lock_counter[self.key] += 1
        await self.lock.acquire()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.lock.locked():
            self.lock.release()
        _memory_lock_counter[self.key] = max(0, _memory_lock_counter[self.key] - 1)
        if _memory_lock_counter[self.key] == 0:
            _memory_locks.pop(self.key, None)
            _memory_lock_counter.pop(self.key, None)

def get_memory_lock(lock_key: str) -> MemoryLockContext:
    """Returns an in-memory lock context manager to elide database advisory locks."""
    return MemoryLockContext(lock_key)

class ComplexityElisionManager:
    """Coordinates mock client dispatching and complexity bypass policies."""
    _shared_redis: Optional[MockRedisClient] = None

    @classmethod
    def get_shared_redis(cls) -> MockRedisClient:
        """Returns the shared mock Redis instance to elide multi-pool overhead."""
        if cls._shared_redis is None:
            cls._shared_redis = MockRedisClient()
        return cls._shared_redis
