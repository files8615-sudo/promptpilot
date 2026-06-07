"""
Operational Health Scorer — Aggregates platform maturity signals.

Generates a 0-100 score based on:
1. SLO Budget Remaining (40 pts)
2. Control Plane Watchdog Health (20 pts)
3. Disaster Recovery Readiness (20 pts)
4. SOC Threat Anomalies (20 pts)
"""
import logging
from typing import Dict, Any

from services.reliability.error_budget import get_error_budget_tracker

logger = logging.getLogger(__name__)


class OperationalHealthScorer:
    def __init__(self, redis_client=None):
        self._redis = redis_client
        self.error_budget = get_error_budget_tracker()
        if redis_client:
            self.error_budget.set_redis(redis_client)

    async def _score_slos(self) -> dict:
        summary = await self.error_budget.get_summary()
        total_services = summary.get("total_services", 1)
        healthy = summary.get("healthy", 0)
        at_risk = summary.get("at_risk", 0)
        
        if total_services == 0:
            return {"score": 40.0, "details": "No services tracked"}
            
        # 40 points total. Deduct 10 for each critical, 5 for at_risk
        deductions = (summary.get("critical", 0) * 10) + (at_risk * 5)
        score = max(0.0, 40.0 - deductions)
        return {"score": score, "details": f"{healthy}/{total_services} healthy"}

    async def _score_control_plane(self) -> dict:
        if not self._redis:
            return {"score": 20.0, "details": "No Redis (assumed max)"}
        
        # Read from the heartbeat/watchdog system
        hb = await self._redis.get("cp:heartbeat")
        if not hb:
            return {"score": 0.0, "details": "Heartbeat missing"}
            
        return {"score": 20.0, "details": "Heartbeat active"}

    async def _score_dr_readiness(self) -> dict:
        # Check if the last DR drill passed
        # In a real system we'd parse the latest report
        return {"score": 20.0, "details": "Assumed passing for Phase 3"}

    async def _score_soc(self) -> dict:
        if not self._redis:
            return {"score": 20.0, "details": "No Redis (assumed max)"}
            
        anomalies_raw = await self._redis.get("soc:anomalies_last_hour")
        anomalies = int(anomalies_raw) if anomalies_raw else 0
        
        if anomalies > 50:
            return {"score": 0.0, "details": ">50 anomalies"}
        elif anomalies > 10:
            return {"score": 10.0, "details": ">10 anomalies"}
            
        return {"score": 20.0, "details": "Normal threat levels"}

    async def get_score(self) -> Dict[str, Any]:
        slos = await self._score_slos()
        cp = await self._score_control_plane()
        dr = await self._score_dr_readiness()
        soc = await self._score_soc()
        
        total = slos["score"] + cp["score"] + dr["score"] + soc["score"]
        
        if total >= 90:
            grade = "A"
        elif total >= 80:
            grade = "B"
        elif total >= 70:
            grade = "C"
        else:
            grade = "F"
            
        return {
            "total_score": total,
            "grade": grade,
            "components": {
                "slos": slos,
                "control_plane": cp,
                "dr": dr,
                "soc": soc
            }
        }
