import logging
from typing import Dict, Any, List

logger = logging.getLogger(__name__)

class FederationCoordinator:
    """
    Multi-Region Runtime Federation.
    Handles data residency constraints, cross-region failover, and sovereign deployments.
    """
    
    # Mock routing table mappings (Tenant -> Allowed Regions)
    RESIDENCY_MAP = {
        "tenant_eu_finance": ["eu-central-1", "eu-west-1"],
        "tenant_us_healthcare": ["us-east-1", "us-gov-west-1"],
        "tenant_global_retail": ["us-east-1", "eu-central-1", "ap-northeast-1"]
    }
    
    # Mock region health
    REGION_HEALTH = {
        "eu-central-1": True,
        "eu-west-1": False, # Mock outage
        "us-east-1": True,
        "us-gov-west-1": True,
        "ap-northeast-1": True
    }
    
    def __init__(self, current_region: str):
        self.current_region = current_region
        
    def determine_target_region(self, tenant_id: str) -> str:
        """
        Determines the optimal, compliant region to process the request.
        """
        allowed_regions = self.RESIDENCY_MAP.get(tenant_id, [self.current_region])
        
        # 1. Enforce Residency constraint
        if self.current_region not in allowed_regions:
            logger.warning(
                f"[FEDERATION] Request from {tenant_id} hit {self.current_region}, "
                f"but residency requires {allowed_regions}. Rerouting..."
            )
            return self._find_healthy_fallback(allowed_regions)
            
        # 2. Check local region health
        if not self.REGION_HEALTH.get(self.current_region, False):
            logger.warning(f"[FEDERATION] Local region {self.current_region} is unhealthy. Attempting failover...")
            return self._find_healthy_fallback(allowed_regions)
            
        return self.current_region
        
    def _find_healthy_fallback(self, allowed_regions: List[str]) -> str:
        """Finds the first available healthy region from the allowed list."""
        for region in allowed_regions:
            if self.REGION_HEALTH.get(region, False):
                logger.info(f"[FEDERATION] Selected fallback region: {region}")
                return region
                
        raise RuntimeError("No healthy regions available that satisfy data residency requirements!")
