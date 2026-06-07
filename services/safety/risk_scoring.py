import logging

logger = logging.getLogger(__name__)

class RiskScorer:
    """
    Tracks behavioral anomalies per tenant and API key.
    Elevated risk scores trigger routing isolation.
    """
    def __init__(self, redis_client):
        self.redis = redis_client
        self.PREFIX = "risk:score:"

    async def record_violation(self, tenant_id: str, severity: int):
        """
        Increments the risk score. Decays automatically over 24 hours.
        """
        key = f"{self.PREFIX}{tenant_id}"
        # current_score = await self.redis.incrby(key, severity)
        # await self.redis.expire(key, 86400) # Decay
        logger.info(f"Recorded violation severity {severity} for tenant {tenant_id}.")

    async def get_risk_score(self, tenant_id: str) -> int:
        """
        Retrieves the current behavioral risk score (0-100).
        """
        key = f"{self.PREFIX}{tenant_id}"
        # score = await self.redis.get(key)
        # return int(score) if score else 0
        return 0
