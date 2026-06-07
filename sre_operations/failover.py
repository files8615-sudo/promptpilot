"""
sre_operations.failover
=======================
Regional Failover and Disaster Recovery (DR) Architecture.

Handles routing traffic between regions (Active-Active or Active-Passive) and
managing synchronization state for DR scenarios.
"""
from __future__ import annotations

import logging
import threading
import time
from enum import Enum
from typing import Dict, List, Optional


logger = logging.getLogger("sre_failover")


class RegionState(str, Enum):
    HEALTHY  = "healthy"
    DEGRADED = "degraded"
    OFFLINE  = "offline"


class FailoverMode(str, Enum):
    ACTIVE_PASSIVE = "active_passive"
    ACTIVE_ACTIVE  = "active_active"


class RegionManager:
    """Manages the global state of deployment regions for DR purposes."""

    def __init__(self, primary_region: str, secondary_region: str, mode: FailoverMode = FailoverMode.ACTIVE_PASSIVE):
        self.primary_region = primary_region
        self.secondary_region = secondary_region
        self.mode = mode
        
        self._lock = threading.RLock()
        self.region_health: Dict[str, RegionState] = {
            self.primary_region: RegionState.HEALTHY,
            self.secondary_region: RegionState.HEALTHY
        }
        
        # Traffic weight distribution: {region: percent}
        self.traffic_weights = self._default_weights()
        self.last_failover_time: Optional[float] = None
        self.failover_reason: Optional[str] = None

    def _default_weights(self) -> Dict[str, int]:
        if self.mode == FailoverMode.ACTIVE_PASSIVE:
            return {self.primary_region: 100, self.secondary_region: 0}
        else:
            return {self.primary_region: 50, self.secondary_region: 50}

    def update_region_health(self, region: str, state: RegionState) -> None:
        """Update the health state of a region (normally done via external health checks)."""
        with self._lock:
            if region in self.region_health and self.region_health[region] != state:
                logger.info(f"Region {region} state changed: {self.region_health[region]} -> {state}")
                self.region_health[region] = state
                self._recalculate_traffic_distribution()

    def _recalculate_traffic_distribution(self) -> None:
        """Automatically adjust traffic based on region health."""
        primary_state = self.region_health[self.primary_region]
        secondary_state = self.region_health[self.secondary_region]

        if primary_state == RegionState.OFFLINE and secondary_state != RegionState.OFFLINE:
            # Auto-failover
            self.initiate_failover(self.secondary_region, "Primary Region Offline (Auto)")
        elif self.mode == FailoverMode.ACTIVE_ACTIVE:
            # Active-Active: Shift weight away from degraded regions
            if primary_state == RegionState.DEGRADED and secondary_state == RegionState.HEALTHY:
                self.traffic_weights = {self.primary_region: 10, self.secondary_region: 90}
            elif secondary_state == RegionState.DEGRADED and primary_state == RegionState.HEALTHY:
                self.traffic_weights = {self.primary_region: 90, self.secondary_region: 10}
            elif primary_state == RegionState.HEALTHY and secondary_state == RegionState.HEALTHY:
                self.traffic_weights = {self.primary_region: 50, self.secondary_region: 50}

    def initiate_failover(self, target_region: str, reason: str) -> None:
        """Force 100% of traffic to a specific region (DR Scenario)."""
        with self._lock:
            if target_region not in self.region_health:
                raise ValueError(f"Unknown region: {target_region}")
            
            logger.warning(f"INITIATING FAILOVER TO {target_region}. Reason: {reason}")
            self.traffic_weights = {
                r: (100 if r == target_region else 0) 
                for r in self.region_health.keys()
            }
            self.last_failover_time = time.time()
            self.failover_reason = reason

    def get_routing_target(self) -> str:
        """
        Determines which region a new request should be routed to.
        In a real edge-proxy, this runs globally. Here it runs locally for simulation.
        """
        import random
        with self._lock:
            rand_val = random.randint(1, 100)
            cumulative = 0
            for region, weight in self.traffic_weights.items():
                cumulative += weight
                if rand_val <= cumulative:
                    return region
            return self.primary_region # Fallback


# Module-level singleton
regional_failover = RegionManager("us-east-1", "us-west-2", FailoverMode.ACTIVE_PASSIVE)
