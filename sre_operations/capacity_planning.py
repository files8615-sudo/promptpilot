"""
sre_operations.capacity_planning
================================
Autoscaling Governance and Demand Forecasting.

Models current API load against provider token budgets and concurrency limits
to dictate when to scale infrastructure out/in and project future constraints.
"""
from __future__ import annotations

import time
import math
import threading
from dataclasses import dataclass
from typing import Dict, List


@dataclass
class CapacityMetrics:
    current_concurrent_requests: int
    current_tokens_per_sec: float
    max_supported_concurrent: int
    max_token_throughput: float
    scale_factor: int  # Number of active application instances


class CapacityPlanner:
    """Monitors system load and advises on autoscaling and provider budget allocation."""

    def __init__(self, initial_instances: int = 3, max_instances: int = 50):
        self._lock = threading.RLock()
        
        # Current state
        self.active_instances = initial_instances
        self.max_instances = max_instances
        self.current_requests = 0
        self.current_tps = 0.0
        
        # System constraints (per instance)
        self.max_requests_per_instance = 100
        self.max_tps_per_instance = 2000.0
        
        # Forecasting history
        self._history_tps: List[float] = []

    def record_utilization(self, current_reqs: int, current_tps: float) -> None:
        with self._lock:
            self.current_requests = current_reqs
            self.current_tps = current_tps
            
            self._history_tps.append(current_tps)
            if len(self._history_tps) > 1440: # keep last 24h assuming 1 min samples
                self._history_tps.pop(0)

    def evaluate_autoscaling(self) -> str:
        """
        Governance logic: Evaluates if the current scale factor is appropriate.
        Returns a string advice: "SCALE_OUT", "SCALE_IN", or "HOLD".
        """
        with self._lock:
            total_req_capacity = self.active_instances * self.max_requests_per_instance
            total_tps_capacity = self.active_instances * self.max_tps_per_instance
            
            req_utilization = self.current_requests / total_req_capacity if total_req_capacity else 0
            tps_utilization = self.current_tps / total_tps_capacity if total_tps_capacity else 0
            
            max_utilization = max(req_utilization, tps_utilization)
            
            if max_utilization > 0.80 and self.active_instances < self.max_instances:
                return "SCALE_OUT"
            elif max_utilization < 0.30 and self.active_instances > 2:
                return "SCALE_IN"
            return "HOLD"

    def forecast_demand_1h(self) -> float:
        """
        Simple linear forecast of TPS for the next hour based on recent history.
        """
        with self._lock:
            if len(self._history_tps) < 10:
                return self.current_tps
                
            # Simple moving average of the last 10 samples
            recent = self._history_tps[-10:]
            trend = (recent[-1] - recent[0]) / 10.0
            
            # Project out 60 minutes
            forecast = self.current_tps + (trend * 60)
            return max(0.0, forecast)


# Module-level singleton
capacity_planner = CapacityPlanner()
