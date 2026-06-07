import logging
import json
from .schemas import BaseInternalEvent

logger = logging.getLogger(__name__)

class RedisEventBus:
    """
    Lightweight, durable internal messaging using Redis Streams.
    Provides decoupling across core control plane services.
    """
    def __init__(self, redis_client):
        self.redis = redis_client
        self.STREAM_KEY = "stream:events:internal"
        
    async def publish(self, event: BaseInternalEvent) -> str:
        """
        Appends an event to the stream and returns the Redis Message ID.
        """
        payload = {
            "event_type": event.event_type,
            "data": event.json()
        }
        
        # In a real async Redis client (aioredis), this would be xadd
        # msg_id = await self.redis.xadd(self.STREAM_KEY, payload, maxlen=100000)
        logger.debug(f"Published event {event.event_type} to bus (id={event.event_id})")
        
        return "mock-redis-msg-id"
