import redis.asyncio as redis
import time

class LaunchGovernor:
    """
    Adaptive Throttling & Artificial Launch Limits.
    Dynamically scales launch quotas based on queue depth and error rates.
    """
    def __init__(self, redis_url: str):
        self.redis = redis.from_url(redis_url)
        
        # Base hard limits for launch day
        self.BASE_MAX_CONCURRENT = 1000
        self.BASE_MAX_ONBOARDING_PER_MIN = 50

    async def evaluate_system_health(self) -> float:
        """
        Returns a health coefficient (0.0 to 1.0).
        1.0 = Perfect Health. 0.0 = Degraded.
        """
        # Read from Redis telemetry (populated by background workers)
        queue_depth = await self.redis.get("telemetry:queue_depth") or 0
        error_rate_5xx = await self.redis.get("telemetry:5xx_rate") or 0.0
        
        queue_depth = int(queue_depth)
        error_rate_5xx = float(error_rate_5xx)

        health = 1.0
        
        if queue_depth > 5000:
            health -= 0.3
        elif queue_depth > 10000:
            health -= 0.6
            
        if error_rate_5xx > 0.01: # 1% error rate
            health -= 0.5
            
        return max(0.1, health) # Never drop below 10% capacity

    async def get_current_limits(self) -> dict:
        health_coeff = await self.evaluate_system_health()
        
        return {
            "max_concurrent_inferences": int(self.BASE_MAX_CONCURRENT * health_coeff),
            "max_orgs_per_minute": int(self.BASE_MAX_ONBOARDING_PER_MIN * health_coeff),
            "provider_burn_throttle_active": health_coeff < 0.5
        }

    async def check_inference_quota(self) -> bool:
        """
        Token bucket check combined with adaptive launch limit.
        """
        limits = await self.get_current_limits()
        current_active = await self.redis.get("telemetry:active_inferences") or 0
        
        if int(current_active) >= limits["max_concurrent_inferences"]:
            return False # Reject with 429 Too Many Requests (Launch Capacity)
        return True
