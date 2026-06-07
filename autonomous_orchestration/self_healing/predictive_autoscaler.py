"""
Predictive Autoscaler
---------------------
ML-driven Horizontal Pod Autoscaler (HPA) logic.
Integrates with MLPredictor to forecast congestion and proactively 
scale the Kubernetes worker sets before SLAs are breached.
"""
import logging
import math
from typing import Dict, Any

logger = logging.getLogger(__name__)

class PredictiveAutoscaler:
    def __init__(self, min_replicas: int = 10, max_replicas: int = 1000):
        self.min_replicas = min_replicas
        self.max_replicas = max_replicas
        self.target_cpu_utilization = 0.70  # Target 70% CPU
        
    def calculate_desired_replicas(self, 
                                   current_replicas: int, 
                                   current_cpu_pct: float, 
                                   predicted_queue_time_ms: float, 
                                   slo_budget_ms: float) -> int:
        """
        Calculate the required number of replicas using a combination of traditional
        CPU-based scaling and predictive SLA preservation.
        """
        # Base CPU scaling (Standard HPA logic)
        cpu_ratio = current_cpu_pct / (self.target_cpu_utilization * 100)
        desired_by_cpu = math.ceil(current_replicas * cpu_ratio)
        
        # Predictive Scaling (SLA-driven)
        # If predicted queue time exceeds 80% of our SLA budget, we aggressively scale up.
        sla_threshold = slo_budget_ms * 0.8
        
        desired_by_sla = current_replicas
        if predicted_queue_time_ms > sla_threshold:
            # Scale proportionally to the SLA violation severity
            sla_ratio = predicted_queue_time_ms / sla_threshold
            # Apply an aggressive multiplier for SLA protection
            desired_by_sla = math.ceil(current_replicas * sla_ratio * 1.5)
            logger.info(f"Predictive scaling triggered: Predicted queue {predicted_queue_time_ms:.1f}ms > {sla_threshold:.1f}ms threshold.")
            
        # We take the maximum of the standard metric and our predictive metric to ensure safety
        desired_replicas = max(desired_by_cpu, desired_by_sla)
        
        # Bound by limits
        desired_replicas = max(self.min_replicas, min(self.max_replicas, desired_replicas))
        
        if desired_replicas != current_replicas:
            logger.info(f"Autoscaler recommending scale: {current_replicas} -> {desired_replicas} replicas")
            
        return desired_replicas

    def generate_hpa_patch(self, deployment_name: str, desired_replicas: int) -> Dict[str, Any]:
        """Generate the Kubernetes API payload to update the deployment scale."""
        return {
            "spec": {
                "replicas": desired_replicas
            }
        }
