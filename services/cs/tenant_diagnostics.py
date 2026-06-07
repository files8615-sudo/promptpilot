import json
import logging
from typing import Dict, Any
from datetime import datetime

logger = logging.getLogger(__name__)

class TenantDiagnostics:
    """
    Customer Success tool for instantly diagnosing the health of a tenant's integrations.
    """
    def __init__(self, db_pool):
        self.db = db_pool

    async def get_health_score(self, org_id: str, tenant_id: str) -> Dict[str, Any]:
        """
        Calculates an aggregate health score based on error rates, latency, and budget proximity.
        Used by CS agents to preemptively reach out before churn.
        """
        # In a real implementation, these would be SQL aggregations
        metrics = {
            "error_rate_30d": 0.002,     # 0.2%
            "avg_latency_ms": 420,
            "budget_utilization": 0.85,  # 85% of monthly cap used
            "cache_hit_rate": 0.18       # 18%
        }
        
        score = 100
        issues = []

        if metrics["error_rate_30d"] > 0.01:
            score -= 20
            issues.append("High routing error rate detected.")
            
        if metrics["avg_latency_ms"] > 1000:
            score -= 10
            issues.append("P95 Latency exceeds 1000ms.")

        if metrics["budget_utilization"] > 0.90:
            score -= 15
            issues.append("Critical budget warning: >90% utilized.")

        if metrics["cache_hit_rate"] < 0.05:
            score -= 5
            issues.append("Poor cache performance. Recommend semantic threshold adjustment.")

        return {
            "tenant_id": tenant_id,
            "health_score": max(0, score),
            "status": "Healthy" if score >= 80 else "At Risk",
            "active_issues": issues,
            "diagnosed_at": datetime.utcnow().isoformat()
        }
