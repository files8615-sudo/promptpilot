import logging
import json
from typing import Any, Dict, Optional
from pydantic import BaseModel, Field

try:
    from redis.asyncio import Redis, from_url
except ImportError:
    # Fallback for older aioredis package if installed directly
    from aioredis import Redis, from_url

logger = logging.getLogger(__name__)

class AnomalyData(BaseModel):
    id: str
    severity: str = Field(..., description="Severity of the anomaly, e.g., low, medium, high")
    confidence: float = Field(..., ge=0.0, le=1.0)
    context: Dict[str, Any] = Field(default_factory=dict)

class MitigationPlan(BaseModel):
    action_type: str
    target_id: str
    new_value: Any
    reason: str

class AutonomousControlLoop:
    def __init__(self, redis_url: str = "redis://localhost:6379/0"):
        self.redis_url = redis_url
        self._redis: Optional[Redis] = None

    async def _get_redis(self) -> Redis:
        if self._redis is None:
            self._redis = from_url(self.redis_url, decode_responses=True)
        return self._redis

    async def evaluate_anomaly(self, anomaly_data: dict) -> dict:
        """
        Evaluate an anomaly and return an execution plan if thresholds are met.
        """
        try:
            data = AnomalyData(**anomaly_data)
        except Exception as e:
            logger.error(f"Invalid anomaly data: {e}")
            return {"status": "error", "message": "Invalid anomaly data format"}

        if data.severity.lower() == "high" and data.confidence > 0.95:
            # Generate mitigation plan
            action_type = data.context.get("recommended_action")
            
            # Enforce whitelist of allowed autonomous actions (prevent mass assignment of budget)
            allowed_actions = {"update_routing_weight", "restart_service", "scale_workers"}
            if action_type not in allowed_actions:
                logger.warning(f"Unauthorized or unsupported autonomous action: {action_type}")
                return {"status": "ignored", "message": "Action not permitted for autonomous execution."}
                
            target_id = data.context.get("target_id", "default_target")
            if not isinstance(target_id, str) or len(target_id) > 100 or not target_id.isalnum() and "_" not in target_id and "-" not in target_id:
                logger.warning(f"Invalid target_id format: {target_id}")
                return {"status": "error", "message": "Invalid target_id format"}

            plan = MitigationPlan(
                action_type=action_type,
                target_id=target_id,
                new_value=data.context.get("new_value", 0),
                reason=f"Autonomously triggered due to high severity anomaly with {data.confidence} confidence."
            )
            logger.info(f"Generated mitigation plan for anomaly {data.id}")
            return {"status": "plan_generated", "plan": plan.model_dump()}
        
        return {"status": "ignored", "message": "Anomaly does not meet threshold for autonomous action."}

    async def execute_mitigation(self, plan: dict) -> bool:
        """
        Execute a mitigation plan to update routing weights or budget caps in Redis.
        """
        try:
            mitigation = MitigationPlan(**plan)
        except Exception as e:
            logger.error(f"Invalid mitigation plan: {e}")
            return False
            
        redis_client = await self._get_redis()
        
        try:
            logger.info(f"Executing mitigation plan: {mitigation.action_type} on {mitigation.target_id}")
            allowed_actions = {"update_routing_weight", "restart_service", "scale_workers"}
            if mitigation.action_type not in allowed_actions:
                logger.error(f"Action '{mitigation.action_type}' is blacklisted for autonomous execution.")
                return False
                
            if mitigation.action_type == "update_routing_weight":
                key = f"routing:weight:{mitigation.target_id}"
                await redis_client.set(key, json.dumps(mitigation.new_value))
                logger.info(f"Successfully updated routing weight for {mitigation.target_id} to {mitigation.new_value}")
                
            elif mitigation.action_type == "update_budget":
                key = f"budget:cap:{mitigation.target_id}"
                await redis_client.set(key, json.dumps(mitigation.new_value))
                logger.info(f"Successfully updated budget cap for {mitigation.target_id} to {mitigation.new_value}")
                
            else:
                logger.warning(f"Unknown action type: {mitigation.action_type}")
                return False
                
            # Log action (mocking DB write here)
            await self._log_action_to_db(mitigation)
            return True
            
        except Exception as e:
            logger.error(f"Failed to execute mitigation plan: {e}")
            # Fallback mechanism
            await self._execute_fallback(mitigation)
            return False
            
    async def _log_action_to_db(self, mitigation: MitigationPlan) -> None:
        """
        Mock database logger for autonomous actions.
        """
        logger.info(f"[DB LOG] Autonomous action recorded: {mitigation.model_dump_json()}")

    async def _execute_fallback(self, mitigation: MitigationPlan) -> None:
        """
        Fallback logic when Redis update fails.
        """
        logger.error(f"Executing fallback for {mitigation.target_id}. Notifying human operators.")

    async def close(self):
        if self._redis:
            await self._redis.close()
