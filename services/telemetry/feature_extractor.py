import logging
from typing import List, Dict, Any
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text

logger = logging.getLogger(__name__)

class FeatureExtractionPipeline:
    def __init__(self, db: AsyncSession):
        self.db = db
        
    async def extract_features(self, limit: int = 1000):
        """
        Reads from telemetry_batches where not exported, extracts features,
        and pushes to routing_outcomes_dataset.
        """
        query = text("""
            SELECT id, event_payload, org_id, tenant_id 
            FROM telemetry_batches 
            WHERE exported_at IS NULL 
            LIMIT :limit
        """)
        res = await self.db.execute(query, {"limit": limit})
        batches = res.fetchall()
        
        if not batches:
            return 0
            
        processed_ids = []
        outcomes = []
        
        for batch in batches:
            batch_id, payload, org_id, tenant_id = batch
            processed_ids.append(batch_id)
            
            # Simple feature extraction simulation
            if payload.get("type") == "routing_decision":
                outcomes.append({
                    "request_id": payload.get("request_id"),
                    "tenant_id": tenant_id,
                    "org_id": org_id,
                    "routed_at": payload.get("timestamp"),
                    "provider_id": payload.get("provider"),
                    "model_id": payload.get("model"),
                    "routing_mode": payload.get("mode", "economic"),
                    "cost_usd": payload.get("cost_usd", 0.0),
                    "latency_ms": payload.get("latency_ms", 0),
                    "tokens_in": payload.get("tokens_in", 0),
                    "tokens_out": payload.get("tokens_out", 0)
                })
                
        if outcomes:
            insert_q = text("""
                INSERT INTO routing_outcomes_dataset 
                (request_id, tenant_id, org_id, routed_at, provider_id, model_id, routing_mode, cost_usd, latency_ms, tokens_in, tokens_out)
                VALUES (:request_id, :tenant_id, :org_id, :routed_at, :provider_id, :model_id, :routing_mode, :cost_usd, :latency_ms, :tokens_in, :tokens_out)
            """)
            for out in outcomes:
                try:
                    await self.db.execute(insert_q, out)
                except Exception as e:
                    logger.error(f"Error inserting outcome for {out['request_id']}: {e}")
                    
        if processed_ids:
            update_q = text("""
                UPDATE telemetry_batches 
                SET exported_at = NOW() 
                WHERE id = ANY(:ids)
            """)
            await self.db.execute(update_q, {"ids": processed_ids})
            
        await self.db.commit()
        return len(processed_ids)
