import logging
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
import random

logger = logging.getLogger(__name__)

class ProviderFailurePrediction:
    def __init__(self, db: AsyncSession):
        self.db = db
        
    async def predict_failures(self):
        """
        Background job to predict provider failures based on degraded health metrics.
        """
        logger.info("Starting provider failure prediction job...")
        
        # Read from provider_health_snapshots to get latest trends
        query = text("""
            SELECT provider_id, AVG(error_rate) as avg_err, AVG(latency_p95) as avg_lat
            FROM provider_health_snapshots
            WHERE sampled_at >= NOW() - INTERVAL '30 minutes'
            GROUP BY provider_id
        """)
        res = await self.db.execute(query)
        health_data = res.fetchall()
        
        for row in health_data:
            provider_id, avg_err, avg_lat = row
            
            # Simple heuristic model for simulation
            # E.g. base failure prob 5%, increases rapidly if error > 5% or latency > 2s
            failure_prob = 0.05
            
            if avg_err and avg_err > 0.05:
                failure_prob += (avg_err * 10)
                
            if avg_lat and avg_lat > 2000:
                failure_prob += 0.4
                
            # Cap at 99%
            failure_prob = min(failure_prob, 0.99)
            
            insert_q = text("""
                INSERT INTO provider_failure_predictions
                (provider_id, failure_probability, prediction_horizon_min, model_version)
                VALUES (:prov, :prob, 15, 'heuristic_v1')
            """)
            await self.db.execute(insert_q, {
                "prov": provider_id,
                "prob": failure_prob
            })
            
        await self.db.commit()
        logger.info("Provider failure prediction complete.")
