"""
Customer SLO System
-------------------
Tracks customer-facing SLO (Service Level Objectives) compliance, 
error budget consumption, and automated alerting based on active telemetry.
"""
import logging
import time
from typing import Dict, Any

logger = logging.getLogger(__name__)

class SLOMetricTracker:
    def __init__(self, target_sli: float = 99.99):
        self.target_sli = target_sli
        self.total_requests = 0
        self.successful_requests = 0
        self.error_budget = 1.0  # Normalized (1.0 = 100% of allowed failure budget remaining)
        
    def record_request(self, success: bool):
        self.total_requests += 1
        if success:
            self.successful_requests += 1
            
        current_sli = (self.successful_requests / self.total_requests) * 100.0 if self.total_requests > 0 else 100.0
        
        # Calculate error budget burn rate
        allowed_failures = self.total_requests * (1.0 - (self.target_sli / 100.0))
        actual_failures = self.total_requests - self.successful_requests
        
        if allowed_failures > 0:
            self.error_budget = max(0.0, 1.0 - (actual_failures / allowed_failures))
        else:
            self.error_budget = 0.0 if actual_failures > 0 else 1.0
            
        if self.error_budget < 0.2:
            logger.warning(f"SLO ALERT: Error budget is severely depleted! Remaining: {self.error_budget * 100.0:.2f}%")

    def get_slo_status(self) -> Dict[str, Any]:
        current_sli = (self.successful_requests / self.total_requests) * 100.0 if self.total_requests > 0 else 100.0
        return {
            "target_sli": self.target_sli,
            "current_sli": round(current_sli, 4),
            "total_requests": self.total_requests,
            "error_budget_remaining_percent": round(self.error_budget * 100.0, 2),
            "status": "HEALTHY" if self.error_budget > 0.5 else "WARNING" if self.error_budget > 0.2 else "CRITICAL"
        }
