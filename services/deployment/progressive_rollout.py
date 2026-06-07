import logging
import json
import uuid
from datetime import datetime
from typing import Dict, Any, List

import redis.asyncio as aioredis
from pydantic import BaseModel

logger = logging.getLogger(__name__)

class RolloutConfig(BaseModel):
    id: str
    strategy: str
    status: str
    payload: Dict[str, Any]
    created_at: str
    updated_at: str


class RolloutManager:
    """
    Manages Safe Progressive Deployments including canary and staged routing.
    """
    def __init__(self, redis_client: aioredis.Redis):
        self.redis = redis_client
        self.error_threshold = 0.05  # 5% error rate threshold
        self.latency_threshold_ms = 1000.0  # 1000ms p99 latency threshold

    async def start_rollout(self, config_payload: Dict[str, Any], strategy: str = "canary") -> str:
        """
        Starts a progressive rollout and stores its state in Redis.
        Returns the unique rollout ID.
        """
        rollout_id = str(uuid.uuid4())
        logger.info(f"Starting {strategy} rollout {rollout_id}")
        
        now = datetime.utcnow().isoformat()
        rollout_data = RolloutConfig(
            id=rollout_id,
            strategy=strategy,
            status="in_progress",
            payload=config_payload,
            created_at=now,
            updated_at=now
        )
        
        try:
            # Store rollout state in Redis
            redis_key = f"rollout:state:{rollout_id}"
            await self.redis.set(redis_key, rollout_data.model_dump_json())
            
            # Initialize metrics for rollout monitoring
            await self.redis.set(f"rollout:metrics:{rollout_id}:errors", 0)
            await self.redis.set(f"rollout:metrics:{rollout_id}:total_requests", 0)
            await self.redis.set(f"rollout:metrics:{rollout_id}:latency_sum", 0)
            
            logger.info(f"Successfully initialized rollout {rollout_id}")
            return rollout_id
        except Exception as e:
            logger.error(f"Failed to start rollout {rollout_id}: {str(e)}", exc_info=True)
            raise

    async def check_rollback_triggers(self, rollout_id: str) -> bool:
        """
        Checks error rates and latencies from Redis metrics.
        Aborts rollout if thresholds are exceeded.
        Returns True if rollback was triggered, False otherwise.
        """
        logger.info(f"Checking rollback triggers for rollout {rollout_id}")
        
        try:
            # Retrieve current metrics from Redis
            errors_raw = await self.redis.get(f"rollout:metrics:{rollout_id}:errors")
            total_raw = await self.redis.get(f"rollout:metrics:{rollout_id}:total_requests")
            latency_sum_raw = await self.redis.get(f"rollout:metrics:{rollout_id}:latency_sum")
            
            if not total_raw:
                logger.debug(f"No traffic yet for rollout {rollout_id}, continuing rollout.")
                return False
                
            errors = int(errors_raw) if errors_raw else 0
            total = int(total_raw)
            latency_sum = float(latency_sum_raw) if latency_sum_raw else 0.0
            
            error_rate = errors / total if total > 0 else 0.0
            avg_latency = latency_sum / total if total > 0 else 0.0
            
            rollback_needed = False
            reasons = []
            
            if error_rate > self.error_threshold:
                rollback_needed = True
                reasons.append(f"Error rate {error_rate:.2%} exceeded threshold {self.error_threshold:.2%}")
                
            if avg_latency > self.latency_threshold_ms:
                rollback_needed = True
                reasons.append(f"Average latency {avg_latency:.2f}ms exceeded threshold {self.latency_threshold_ms}ms")
                
            if rollback_needed:
                logger.warning(f"Rollback triggered for rollout {rollout_id}. Reasons: {', '.join(reasons)}")
                await self._abort_rollout(rollout_id, reasons)
                return True
                
            logger.info(f"Rollout {rollout_id} is healthy. Error rate: {error_rate:.2%}, Avg latency: {avg_latency:.2f}ms")
            return False
            
        except Exception as e:
            logger.error(f"Error checking rollback triggers for {rollout_id}: {str(e)}", exc_info=True)
            raise

    async def _abort_rollout(self, rollout_id: str, reasons: List[str]) -> None:
        """
        Internal method to mark a rollout as aborted in Redis.
        """
        redis_key = f"rollout:state:{rollout_id}"
        state_raw = await self.redis.get(redis_key)
        
        if not state_raw:
            logger.error(f"Cannot abort rollout {rollout_id}: state not found in Redis.")
            return
            
        state_data = json.loads(state_raw)
        state_data["status"] = "aborted"
        state_data["updated_at"] = datetime.utcnow().isoformat()
        state_data["abort_reasons"] = reasons
        
        await self.redis.set(redis_key, json.dumps(state_data))
        logger.info(f"Rollout {rollout_id} successfully aborted in Redis.")
