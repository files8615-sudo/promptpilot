import logging
from typing import Dict, Optional

logger = logging.getLogger(__name__)

class RegionalRouter:
    """
    Evaluates incoming requests and routes them to the optimal regional cluster
    based on latency, cluster health, and tenant data residency requirements.
    """
    def __init__(self):
        self.regions = ["us-east-1", "eu-central-1", "ap-northeast-1"]
        self.current_region = "us-east-1" # Mock local region

    async def get_optimal_region(self, tenant_id: str, residency_requirement: Optional[str] = None) -> str:
        """
        Determine the best region for a specific tenant's request.
        """
        # Strict compliance override
        if residency_requirement:
            if residency_requirement not in self.regions:
                raise ValueError(f"Required region {residency_requirement} is offline or invalid.")
            return residency_requirement
            
        # In a real system, we'd check Redis for rolling latency averages
        # For this prototype, we default to local region unless degraded.
        logger.debug(f"Routing tenant {tenant_id} to primary region {self.current_region}")
        return self.current_region
