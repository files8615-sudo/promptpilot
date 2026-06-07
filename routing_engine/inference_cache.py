"""
Inference Cache
Semantic and exact-match caching for LLM responses.

Layers:
  L1 - Exact hash match (in-memory LRU)
  L2 - Redis/disk-backed exact match
  L3 - Semantic similarity match (embedding-based, optional)

Cache keys are built from: model, messages hash, temperature, max_tokens.
Only deterministic (temp=0) requests are cached by default.
"""
from __future__ import annotations
import hashlib
import json
import time
import threading
import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Optional, Any
import os

logger = logging.getLogger(__name__)


@dataclass
class CacheEntry:
    key: str
    response: dict
    provider_id: str
    model: str
    created_at: float = field(default_factory=time.time)
    hit_count: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    ttl_s: float = 3600.0

    def is_expired(self) -> bool:
        return time.time() > self.created_at + self.ttl_s

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "provider_id": self.provider_id,
            "model": self.model,
            "created_at": self.created_at,
            "hit_count": self.hit_count,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": self.cost_usd,
            "ttl_s": self.ttl_s,
        }


class LRUCache:
    """Thread-safe LRU cache with TTL eviction"""

    def __init__(self, max_size: int = 1000):
        self.max_size = max_size
        self._cache: OrderedDict[str, CacheEntry] = OrderedDict()
        self._lock = threading.Lock()

        # Stats
        self.hits = 0
        self.misses = 0
        self.evictions = 0
        self.insertions = 0

    def get(self, key: str) -> Optional[CacheEntry]:
        with self._lock:
            if key not in self._cache:
                self.misses += 1
                return None

            entry = self._cache[key]
            if entry.is_expired():
                del self._cache[key]
                self.misses += 1
                return None

            # Move to end (most recently used)
            self._cache.move_to_end(key)
            entry.hit_count += 1
            self.hits += 1
            return entry

    def set(self, key: str, entry: CacheEntry):
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                self._cache[key] = entry
            else:
                self._cache[key] = entry
                self.insertions += 1
                while len(self._cache) > self.max_size:
                    evicted_key = next(iter(self._cache))
                    del self._cache[evicted_key]
                    self.evictions += 1

    def delete(self, key: str):
        with self._lock:
            self._cache.pop(key, None)

    def clear(self):
        with self._lock:
            self._cache.clear()

    @property
    def hit_rate(self) -> float:
        total = self.hits + self.misses
        return self.hits / total if total > 0 else 0.0

    @property
    def size(self) -> int:
        return len(self._cache)

    def stats(self) -> dict:
        return {
            "size": self.size,
            "max_size": self.max_size,
            "hits": self.hits,
            "misses": self.misses,
            "evictions": self.evictions,
            "insertions": self.insertions,
            "hit_rate": round(self.hit_rate, 4),
        }

    def entries_info(self) -> list[dict]:
        with self._lock:
            return [e.to_dict() for e in self._cache.values()]


class InferenceCache:
    """
    Multi-layer inference cache.
    L1: in-process LRU
    L2: Redis (optional, requires redis-py)
    """

    _instance: Optional["InferenceCache"] = None
    _lock = threading.Lock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._l1 = LRUCache(max_size=2000)
                cls._instance._redis_client = None
                cls._instance._redis_available = False
                cls._instance._redis_prefix = "llm_cache:"
                cls._instance._redis_ttl = 3600
                cls._instance._init_redis()
                cls._instance.tokens_saved = 0
                cls._instance.cost_saved_usd = 0.0
        return cls._instance

    def _init_redis(self):
        try:
            import redis
            redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/1")
            self._redis_client = redis.from_url(redis_url, decode_responses=True, socket_timeout=0.2)
            self._redis_client.ping()
            self._redis_available = True
            logger.info("InferenceCache: Redis L2 cache connected at %s", redis_url)
        except Exception as e:
            logger.info("InferenceCache: Redis not available (%s). Using L1 only.", e)
            self._redis_available = False

    @staticmethod
    def build_cache_key(
        model: str,
        messages: list[dict],
        temperature: float = 0.0,
        max_tokens: int = 1024,
        system: str = "",
    ) -> str:
        """Build a deterministic cache key"""
        payload = json.dumps(
            {
                "model": model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "system": system,
            },
            sort_keys=True,
            ensure_ascii=True,
        )
        return hashlib.sha256(payload.encode()).hexdigest()

    def should_cache(self, temperature: float) -> bool:
        """Only cache near-deterministic responses"""
        return temperature <= 0.1

    def get(self, key: str) -> Optional[CacheEntry]:
        # L1 check
        entry = self._l1.get(key)
        if entry:
            return entry

        # L2 Redis check
        if self._redis_available:
            try:
                raw = self._redis_client.get(f"{self._redis_prefix}{key}")
                if raw:
                    data = json.loads(raw)
                    entry = CacheEntry(
                        key=key,
                        response=data["response"],
                        provider_id=data["provider_id"],
                        model=data["model"],
                        created_at=data["created_at"],
                        hit_count=data.get("hit_count", 0),
                        input_tokens=data.get("input_tokens", 0),
                        output_tokens=data.get("output_tokens", 0),
                        cost_usd=data.get("cost_usd", 0.0),
                        ttl_s=data.get("ttl_s", 3600.0),
                    )
                    if not entry.is_expired():
                        # Promote to L1
                        self._l1.set(key, entry)
                        entry.hit_count += 1
                        return entry
            except Exception as e:
                logger.warning("Redis cache GET error: %s", e)

        return None

    def set(
        self,
        key: str,
        response: dict,
        provider_id: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
        ttl_s: float = 3600.0,
    ):
        entry = CacheEntry(
            key=key,
            response=response,
            provider_id=provider_id,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd,
            ttl_s=ttl_s,
        )
        self._l1.set(key, entry)

        if self._redis_available:
            try:
                payload = json.dumps({
                    "response": response,
                    "provider_id": provider_id,
                    "model": model,
                    "created_at": entry.created_at,
                    "hit_count": 0,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "cost_usd": cost_usd,
                    "ttl_s": ttl_s,
                })
                self._redis_client.setex(
                    f"{self._redis_prefix}{key}",
                    int(ttl_s),
                    payload,
                )
            except Exception as e:
                logger.warning("Redis cache SET error: %s", e)

    def record_cache_hit_savings(self, input_tokens: int, output_tokens: int, cost_usd: float):
        self.tokens_saved += input_tokens + output_tokens
        self.cost_saved_usd += cost_usd

    def invalidate(self, key: str):
        self._l1.delete(key)
        if self._redis_available:
            try:
                self._redis_client.delete(f"{self._redis_prefix}{key}")
            except Exception:
                pass

    def flush(self):
        self._l1.clear()
        if self._redis_available:
            try:
                keys = self._redis_client.keys(f"{self._redis_prefix}*")
                if keys:
                    self._redis_client.delete(*keys)
            except Exception:
                pass

    def stats(self) -> dict:
        return {
            "l1": self._l1.stats(),
            "l2_available": self._redis_available,
            "total_tokens_saved": self.tokens_saved,
            "total_cost_saved_usd": round(self.cost_saved_usd, 6),
        }


# Module-level singleton
inference_cache = InferenceCache()
