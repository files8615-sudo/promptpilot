import logging
import os
from typing import Optional, List, Dict, Any
from fastapi import APIRouter, Depends, HTTPException, Query, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from pydantic import BaseModel

from dependencies import get_db
from services.auth_service import get_current_user_required
from services.telemetry.ingestor import get_ingestor

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/telemetry", tags=["P15 Telemetry"])

class TelemetryEvent(BaseModel):
    event_type: str
    tenant_id: str
    org_id: str
    request_id: str
    payload: Dict[str, Any]

class IngestBatch(BaseModel):
    events: List[TelemetryEvent]

def verify_ingest_key(api_key: str = Header(None)):
    expected = os.environ.get("TELEMETRY_INGEST_KEY", "dev_telemetry_key")
    if not api_key or api_key != expected:
        raise HTTPException(status_code=403, detail="Invalid telemetry ingest key")

@router.post("/ingest", dependencies=[Depends(verify_ingest_key)])
async def ingest_telemetry(batch: IngestBatch):
    ingestor = get_ingestor()
    for e in batch.events:
        await ingestor.record(
            event_type=e.event_type,
            tenant_id=e.tenant_id,
            org_id=e.org_id,
            request_id=e.request_id,
            payload=e.payload
        )
    return {"status": "accepted", "count": len(batch.events)}

@router.get("/routing-outcomes")
async def get_routing_outcomes(
    tenant_id: Optional[str] = Query(None),
    from_dt: Optional[str] = Query(None),
    to_dt: Optional[str] = Query(None),
    limit: int = Query(100),
    db: AsyncSession = Depends(get_db),
    current_user = Depends(get_current_user_required)
):
    try:
        query = """
            SELECT request_id, provider_id, model_id, routing_mode, eqs_score_pre, 
                   eqs_score_post, latency_ms, tokens_in, tokens_out, cost_usd, 
                   cache_hit, escalated, error_code, retry_count, routed_at
            FROM routing_outcomes_dataset
            WHERE 1=1
        """
        params = {"limit": limit}
        
        if tenant_id:
            query += " AND tenant_id = :tenant_id"
            params["tenant_id"] = tenant_id
        if from_dt:
            query += " AND routed_at >= :from_dt"
            params["from_dt"] = from_dt
        if to_dt:
            query += " AND routed_at <= :to_dt"
            params["to_dt"] = to_dt
            
        query += " ORDER BY routed_at DESC LIMIT :limit"
        
        res = await db.execute(text(query), params)
        outcomes = []
        for r in res.fetchall():
            outcomes.append({
                "request_id": r[0],
                "provider_id": r[1],
                "model_id": r[2],
                "routing_mode": r[3],
                "eqs_score_pre": r[4],
                "eqs_score_post": r[5],
                "latency_ms": r[6],
                "tokens_in": r[7],
                "tokens_out": r[8],
                "cost_usd": float(r[9]),
                "cache_hit": r[10],
                "escalated": r[11],
                "error_code": r[12],
                "retry_count": r[13],
                "routed_at": r[14].isoformat() if r[14] else None
            })
        return {"outcomes": outcomes}
    except Exception as e:
        logger.error(f"Error in /routing-outcomes: {e}")
        raise HTTPException(status_code=500, detail="Error fetching outcomes")

@router.get("/anomalies")
async def get_anomalies(
    tenant_id: Optional[str] = Query(None),
    cluster_type: Optional[str] = Query(None),
    from_dt: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user = Depends(get_current_user_required)
):
    try:
        query = """
            SELECT cluster_id, tenant_id, cluster_type, member_count, anomaly_score, resolved, detected_at
            FROM anomaly_clusters
            WHERE 1=1
        """
        params = {}
        if tenant_id:
            query += " AND tenant_id = :tenant_id"
            params["tenant_id"] = tenant_id
        if cluster_type:
            query += " AND cluster_type = :cluster_type"
            params["cluster_type"] = cluster_type
        if from_dt:
            query += " AND detected_at >= :from_dt"
            params["from_dt"] = from_dt
            
        query += " ORDER BY detected_at DESC LIMIT 50"
        
        res = await db.execute(text(query), params)
        anomalies = []
        for r in res.fetchall():
            anomalies.append({
                "cluster_id": r[0],
                "tenant_id": r[1],
                "cluster_type": r[2],
                "member_count": r[3],
                "anomaly_score": r[4],
                "resolved": r[5],
                "detected_at": r[6].isoformat() if r[6] else None
            })
        return {"anomalies": anomalies}
    except Exception as e:
        logger.error(f"Error in /anomalies: {e}")
        raise HTTPException(status_code=500, detail="Error fetching anomalies")

@router.get("/provider-predictions")
async def get_provider_predictions(
    provider_id: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user = Depends(get_current_user_required)
):
    try:
        query = """
            SELECT provider_id, failure_probability, prediction_horizon_min, model_version, predicted_at
            FROM provider_failure_predictions
        """
        params = {}
        if provider_id:
            query += " WHERE provider_id = :prov"
            params["prov"] = provider_id
            
        query += " ORDER BY predicted_at DESC LIMIT 20"
        
        res = await db.execute(text(query), params)
        predictions = []
        for r in res.fetchall():
            prob = r[1]
            risk_level = "low"
            if prob > 0.8:
                risk_level = "critical"
            elif prob > 0.5:
                risk_level = "high"
            elif prob > 0.2:
                risk_level = "medium"
                
            predictions.append({
                "provider_id": r[0],
                "failure_probability": prob,
                "risk_level": risk_level,
                "horizon_min": r[2],
                "model_version": r[3],
                "predicted_at": r[4].isoformat() if r[4] else None
            })
        
        # Deduplicate to show only latest per provider if no provider specified
        if not provider_id:
            dedup = {}
            for p in predictions:
                if p["provider_id"] not in dedup:
                    dedup[p["provider_id"]] = p
            predictions = list(dedup.values())
            
        return {"predictions": predictions}
    except Exception as e:
        logger.error(f"Error in /provider-predictions: {e}")
        raise HTTPException(status_code=500, detail="Error fetching predictions")
