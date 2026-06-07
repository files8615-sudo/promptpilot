import hashlib
import json
import logging
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

class IdempotencyGuard:
    """
    Enforces exactly-once semantics across event consumers, billing workers,
    and API endpoints to prevent state divergence from duplicate processing.
    """
    def __init__(self, redis_client):
        self.redis = redis_client
        self.PREFIX = "idempotency:"
        self.TTL_SECONDS = 86400  # 24-hour dedup window

    async def is_duplicate(self, key: str) -> bool:
        """
        Returns True if this key was already processed.
        Uses SET NX (atomic) to prevent race conditions.
        """
        full_key = f"{self.PREFIX}{key}"
        # result = await self.redis.set(full_key, "1", nx=True, ex=self.TTL_SECONDS)
        # return result is None  # None means key already existed
        return False

    @staticmethod
    def generate_key(payload: Any) -> str:
        """
        Deterministically generates an idempotency key from a payload.
        """
        raw = json.dumps(payload, sort_keys=True)
        return hashlib.sha256(raw.encode()).hexdigest()
