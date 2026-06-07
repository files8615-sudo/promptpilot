import logging
from typing import List

from pydantic import BaseModel
import redis.asyncio as aioredis

logger = logging.getLogger(__name__)

class DriftAnomaly(BaseModel):
    metric_name: str
    current_value: float
    baseline_value: float
    deviation_percentage: float
    severity: str


class DriftDetector:
    """
    Implements Runtime Drift Detection to identify anomalies
    by comparing real-time metrics against historical baselines.
    """
    def __init__(self, redis_client: aioredis.Redis):
        self.redis = redis_client
        # Deviation thresholds for determining severity
        self.critical_threshold = 0.50  # 50% deviation
        self.warning_threshold = 0.20   # 20% deviation

    async def detect_drift(self, metric_window: str = "15m", baseline_window: str = "24h") -> List[DriftAnomaly]:
        """
        Compare real-time metrics (latency, cost, escalation rates) against historical baselines.
        Returns a list of identified drift anomalies.
        """
        logger.info(f"Detecting metric drift comparing window '{metric_window}' against baseline '{baseline_window}'")
        anomalies: List[DriftAnomaly] = []
        
        metrics_to_check = [
            "latency_p99",
            "cost_per_token",
            "escalation_rate",
            "error_rate"
        ]
        
        try:
            for metric in metrics_to_check:
                # Retrieve the aggregated values for current and baseline windows from Redis
                current_raw = await self.redis.get(f"metrics:{metric}:window:{metric_window}")
                baseline_raw = await self.redis.get(f"metrics:{metric}:baseline:{baseline_window}")
                
                if not current_raw or not baseline_raw:
                    logger.debug(f"Insufficient data for metric {metric}. Skipping drift detection.")
                    continue
                    
                current_val = float(current_raw)
                baseline_val = float(baseline_raw)
                
                if baseline_val == 0.0:
                    logger.debug(f"Baseline for metric {metric} is 0. Cannot compute percentage drift.")
                    continue
                    
                deviation = (current_val - baseline_val) / baseline_val
                abs_deviation = abs(deviation)
                
                if abs_deviation > self.warning_threshold:
                    severity = "critical" if abs_deviation > self.critical_threshold else "warning"
                    
                    anomaly = DriftAnomaly(
                        metric_name=metric,
                        current_value=current_val,
                        baseline_value=baseline_val,
                        deviation_percentage=deviation * 100,
                        severity=severity
                    )
                    anomalies.append(anomaly)
                    logger.warning(
                        f"Drift detected in {metric}: {anomaly.deviation_percentage:.2f}% "
                        f"deviation ({severity}). Current: {current_val}, Baseline: {baseline_val}"
                    )
                    
            logger.info(f"Drift detection completed. Found {len(anomalies)} anomalies.")
            return anomalies
            
        except Exception as e:
            logger.error(f"Failed to execute drift detection: {str(e)}", exc_info=True)
            raise
