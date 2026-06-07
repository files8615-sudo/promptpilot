import os
import random
import logging
from typing import Dict, Any, Optional
from dataclasses import dataclass

logger = logging.getLogger(__name__)

@dataclass
class RegionInfo:
    name: str
    available_capacity: float
    latency_ms: float
    status: str

class DistributedScheduler:
    """Execution Placement Engine for Autonomous Workload Balancing."""
    
    def __init__(self):
        self.regions = {
            "us-east": RegionInfo("us-east", 1.0, 20.0, "HEALTHY"),
            "us-west": RegionInfo("us-west", 1.0, 60.0, "HEALTHY"),
            "eu-central": RegionInfo("eu-central", 1.0, 150.0, "HEALTHY"),
        }
        self.local_region = os.getenv("REGION", "us-east")
        
    def calculate_placement(self, payload: Dict[str, Any]) -> str:
        """Determines the optimal region for workload placement based on affinity and load."""
        tenant_id = payload.get("tenant_id")
        data_residency = payload.get("data_residency")
        
        # 1. Hard Data Residency Constraints
        if data_residency and data_residency in self.regions:
            if self.regions[data_residency].status == "HEALTHY":
                return data_residency
                
        # 2. Execution Affinity Routing (Locality)
        if self.regions[self.local_region].status == "HEALTHY" and self.regions[self.local_region].available_capacity > 0.1:
            return self.local_region
            
        # 3. Autonomous Workload Balancing (Failover)
        available_regions = [r for r in self.regions.values() if r.status == "HEALTHY" and r.available_capacity > 0.1]
        if not available_regions:
            # Fallback to local region if everywhere is overloaded, rely on queue federation
            return self.local_region
            
        # Pick best based on latency and capacity
        best_region = min(available_regions, key=lambda r: r.latency_ms / r.available_capacity)
        logger.warning(f"Regional overflow triggered. Rerouting execution for tenant {tenant_id} to {best_region.name}")
        return best_region.name
