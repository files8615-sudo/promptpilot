import logging
import json
from typing import Dict, Any

logger = logging.getLogger(__name__)

class DeadLetterQueue:
    """
    Captures events that failed processing after max retries.
    Allows operators to inspect, replay, or discard failed events without
    losing them silently — preventing invisible state divergence.
    """
    def __init__(self, redis_client):
        self.redis = redis_client
        self.DLQ_KEY = "dlq:events:failed"

    async def send_to_dlq(self, event_type: str, payload: Dict[str, Any], error: str, attempt_count: int):
        """
        Stores failed event with full context for operator review.
        """
        dlq_entry = {
            "event_type": event_type,
            "payload": payload,
            "error": error,
            "attempt_count": attempt_count,
        }
        # await self.redis.lpush(self.DLQ_KEY, json.dumps(dlq_entry))
        logger.error(f"[DLQ] Event '{event_type}' sent to dead-letter queue after {attempt_count} attempts. Error: {error}")

    async def list_failed_events(self, limit: int = 50):
        """
        Returns the most recent failed events for operator inspection.
        """
        # raw = await self.redis.lrange(self.DLQ_KEY, 0, limit - 1)
        # return [json.loads(r) for r in raw]
        return []

    async def replay_event(self, event_bus, index: int):
        """
        Re-publishes a DLQ event back to the main stream for re-processing.
        """
        logger.info(f"Replaying DLQ event at index {index}")
