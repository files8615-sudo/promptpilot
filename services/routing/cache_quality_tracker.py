"""
Cache Quality Tracker — Quality-weighted reinforcement of semantic cache entries.
Avoids bad cached answers by tracking user acceptance, retry rates, and rejection events.
"""
from __future__ import annotations

import logging
import threading
from typing import Dict, Optional
from services.redis_client_wrapper import get_redis_wrapper

logger = logging.getLogger(__name__)

# Minimum cache quality threshold; below this, cache is bypassed to avoid bad output drift
MIN_CACHE_QUALITY_THRESHOLD = 0.40

class CacheQualityEntry:
    def __init__(
        self,
        cache_key: str,
        acceptance_count: int = 1,
        retry_count: int = 0,
        escalation_count: int = 0,
        rejection_count: int = 0,
        total_hits: int = 1,
    ) -> None:
        self.cache_key = cache_key
        self.acceptance_count = acceptance_count
        self.retry_count = retry_count
        self.escalation_count = escalation_count
        self.rejection_count = rejection_count
        self.total_hits = total_hits

    @property
    def acceptance_rate(self) -> float:
        return max(0.0, min(1.0, self.acceptance_count / max(1, self.total_hits)))

    @property
    def retry_rate(self) -> float:
        return max(0.0, min(1.0, self.retry_count / max(1, self.total_hits)))

    @property
    def escalation_rate(self) -> float:
        return max(0.0, min(1.0, self.escalation_count / max(1, self.total_hits)))

    @property
    def rejection_rate(self) -> float:
        return max(0.0, min(1.0, self.rejection_count / max(1, self.total_hits)))

    @property
    def quality_score(self) -> float:
        # Combined score calculation
        score = (
            self.acceptance_rate *
            (1.0 - self.retry_rate) *
            (1.0 - self.escalation_rate) *
            (1.0 - self.rejection_rate)
        )
        return max(0.0, min(1.0, score))


class CacheQualityTracker:
    """
    Tracks and reinforces quality metrics on semantic cache keys.
    Prevents cache over-optimization from driving down output quality (optimization drift).
    """
    def __init__(self, redis_client=None) -> None:
        self._redis = redis_client
        self._lock = threading.Lock()
        self._local_db: Dict[str, CacheQualityEntry] = {}

    def _get_client(self):
        if self._redis:
            return self._redis
        wrapper = get_redis_wrapper()
        if wrapper and wrapper.health.is_available:
            return wrapper.get_raw_client()
        return None

    def record_hit(self, cache_key: str) -> None:
        """
        Record hit in local memory (HOT PATH).
        """
        with self._lock:
            entry = self._local_db.setdefault(cache_key, CacheQualityEntry(cache_key))
            entry.total_hits += 1

    def record_feedback(
        self,
        cache_key: str,
        accepted: bool = True,
        retry: bool = False,
        escalated: bool = False,
        rejected: bool = False,
    ) -> None:
        """
        Record feedback in local memory (HOT PATH).
        """
        with self._lock:
            entry = self._local_db.setdefault(cache_key, CacheQualityEntry(cache_key))
            entry.total_hits += 1
            if accepted: entry.acceptance_count += 1
            if retry: entry.retry_count += 1
            if escalated: entry.escalation_count += 1
            if rejected: entry.rejection_count += 1

    async def record_feedback_async(
        self,
        cache_key: str,
        accepted: bool = True,
        retry: bool = False,
        escalated: bool = False,
        rejected: bool = False,
    ) -> None:
        """
        Async updates to Redis (COLD PATH).
        """
        r = self._get_client()
        if not r:
            return
        try:
            pipe = r.pipeline()
            key = f"cache_quality:{cache_key}"
            pipe.hincrby(key, "total_hits", 1)
            if accepted: pipe.hincrby(key, "acceptance_count", 1)
            if retry: pipe.hincrby(key, "retry_count", 1)
            if escalated: pipe.hincrby(key, "escalation_count", 1)
            if rejected: pipe.hincrby(key, "rejection_count", 1)
            pipe.expire(key, 86400 * 7)
            await pipe.execute()
        except Exception as exc:
            logger.debug("Failed async record of cache feedback in Redis (silently continuing): %s", exc)

    def is_cache_entry_reusable_sync(self, cache_key: str) -> bool:
        """
        Check if a cache entry is still eligible for reuse (HOT PATH).
        """
        with self._lock:
            entry = self._local_db.get(cache_key)
            if not entry:
                return True
            return entry.quality_score >= MIN_CACHE_QUALITY_THRESHOLD

    def get_quality_score_sync(self, cache_key: str) -> float:
        """
        Get cache quality score (HOT PATH).
        """
        with self._lock:
            entry = self._local_db.get(cache_key)
            if not entry:
                return 1.0
            return entry.quality_score

_tracker_instance: Optional[CacheQualityTracker] = None

def get_cache_quality_tracker() -> CacheQualityTracker:
    global _tracker_instance
    if _tracker_instance is None:
        _tracker_instance = CacheQualityTracker()
    return _tracker_instance
