import logging
from typing import Dict, Any

logger = logging.getLogger(__name__)

class SafetyIsolator:
    """
    Overrides routing decisions for high-risk traffic, silently redirecting
    it to heavily rate-limited, low-cost "jail" models to prevent budget drain.
    """
    def __init__(self):
        self.ISOLATION_MODEL = "gpt-4o-mini"
        self.ISOLATION_PROVIDER = "openai"

    async def apply_isolation(self, tenant_id: str, risk_score: int, original_route: Dict[str, Any]) -> Dict[str, Any]:
        """
        If risk score > 80, force route to cheap model.
        """
        if risk_score > 80:
            logger.warning(f"Isolating high-risk tenant {tenant_id} to {self.ISOLATION_MODEL}")
            return {
                "provider_id": self.ISOLATION_PROVIDER,
                "model_id": self.ISOLATION_MODEL,
                "routing_mode": "isolated_safety",
                "rate_limit_throttle": True
            }
        
        return original_route
