"""
Tier Execution Caps — Economic budget enforcement per plan tier.
Protects operating margins from excessive premium model consumption.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Dict, List, Optional
from services.redis_client_wrapper import get_redis_wrapper

logger = logging.getLogger(__name__)

# Premium Execution Limits (Max ratio of high-complexity / Tier 2 requests allowed)
TIER_PREMIUM_CAPS = {
    "free": 0.0,
    "free_byok": 0.0,
    "pro": 0.10,  # 10% maximum premium allocation
    "team": 0.20, # 20% maximum premium allocation (lowered from 25% to protect margins)
    "enterprise": 0.50, # 50% maximum premium allocation
}

class TierExecutionCaps:
    """
    Enforces economic execution caps on premium model routing.
    Tracks the rolling ratio of premium (Tier 2/high-cost) requests
    per tenant/user over a sliding window.
    """
    def __init__(self, redis_client=None, window_size: int = 20) -> None:
        self._redis = redis_client
        self._window_size = window_size
        self._lock = threading.Lock()
        self._local_history: Dict[str, List[bool]] = {}

    def _get_client(self):
        if self._redis:
            return self._redis
        wrapper = get_redis_wrapper()
        if wrapper and wrapper.health.is_available:
            return wrapper.get_raw_client()
        return None

    def record_routing_decision(self, user_id: str, plan_code: str, is_premium: bool) -> None:
        """
        Record decision synchronously to the local thread-safe in-memory cache (HOT PATH).
        """
        with self._lock:
            history = self._local_history.setdefault(user_id, [])
            history.append(is_premium)
            if len(history) > self._window_size:
                history.pop(0)

    async def record_routing_decision_async(self, user_id: str, plan_code: str, is_premium: bool) -> None:
        """
        Async updates to Redis (COLD PATH).
        Runs in background without blocking inference.
        """
        r = self._get_client()
        if not r:
            return
        try:
            key = f"tier_caps:history:{user_id}"
            pipe = r.pipeline()
            val = "1" if is_premium else "0"
            pipe.rpush(key, val)
            pipe.ltrim(key, -self._window_size, -1)
            pipe.expire(key, 3600)
            await pipe.execute()
        except Exception as exc:
            logger.debug("Failed async record of routing decision in Redis (silently continuing): %s", exc)

    def get_premium_ratio_sync(self, user_id: str) -> float:
        """
        Synchronously compute the rolling ratio from in-memory cache (HOT PATH).
        """
        with self._lock:
            history = self._local_history.get(user_id, [])
            if not history:
                return 0.0
            return sum(1 for x in history if x) / len(history)

    def is_premium_allowed_sync(self, user_id: str, plan_code: str) -> bool:
        """
        Determine if user is allowed to route to premium (HOT PATH).
        """
        plan = (plan_code or "free").lower().strip()
        cap = TIER_PREMIUM_CAPS.get(plan, 0.0)
        if cap <= 0.0:
            return False

        ratio = self.get_premium_ratio_sync(user_id)
        with self._lock:
            history_len = len(self._local_history.get(user_id, []))
        if history_len < 5:
            return True

        return ratio <= cap

_instance: Optional[TierExecutionCaps] = None

def get_tier_execution_caps() -> TierExecutionCaps:
    global _instance
    if _instance is None:
        _instance = TierExecutionCaps()
    return _instance

def reset_tier_execution_caps() -> None:
    global _instance
    _instance = None
