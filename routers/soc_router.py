from fastapi import APIRouter, Depends, HTTPException, Query, Header
from typing import Dict, Any, List
import logging

from services.soc.threat_scorer import get_threat_scorer
from services.soc.security_event_pipeline import get_pipeline

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/internal/soc", tags=["soc"])

def verify_admin(x_admin_api_key: str = Header(None, alias="X-Admin-API-Key")):
    """Admin verification for internal endpoints."""
    import os
    import secrets
    expected = os.getenv("ADMIN_API_KEY")
    if not expected or expected == "dev_admin_key" or not x_admin_api_key:
        raise HTTPException(status_code=403, detail="Unauthorized admin access")
    if not secrets.compare_digest(x_admin_api_key, expected):
        raise HTTPException(status_code=403, detail="Unauthorized admin access")

@router.get("/threats", dependencies=[Depends(verify_admin)])
async def get_threats(tenant_id: str = None) -> Dict[str, Any]:
    """Retrieve current threat scores for a tenant or all tenants."""
    scorer = get_threat_scorer()
    
    if tenant_id:
        score = await scorer.get_score(tenant_id)
        return {"tenant_id": tenant_id, "score": score, "state": "frozen" if score >= 90 else ("alert" if score >= 70 else "normal")}
    
    # Normally we'd scan all active tenants, but for this mock we just return an empty list if no tenant specified
    return {"message": "Specify tenant_id to view threats (global scan not implemented in this phase)"}

@router.post("/freeze/{tenant_id}", dependencies=[Depends(verify_admin)])
async def freeze_tenant(tenant_id: str) -> Dict[str, Any]:
    """Manually freeze a tenant due to security concerns."""
    scorer = get_threat_scorer()
    await scorer.freeze_tenant(tenant_id)
    return {"status": "success", "message": f"Tenant {tenant_id} frozen."}

@router.get("/events", dependencies=[Depends(verify_admin)])
async def get_recent_events(limit: int = 50) -> List[Dict[str, Any]]:
    """Retrieve recent security events."""
    pipeline = get_pipeline()
    engine = pipeline._get_engine()
    if not engine:
        raise HTTPException(status_code=503, detail="Database engine unavailable")
    
    try:
        from sqlalchemy import text
        query = text("SELECT * FROM security_events ORDER BY timestamp DESC LIMIT :limit")
        async with engine.connect() as conn:
            result = await conn.execute(query, {"limit": limit})
            events = []
            for row in result:
                events.append({
                    "id": row.id,
                    "event_type": row.event_type,
                    "tenant_id": row.tenant_id,
                    "severity": row.severity,
                    "timestamp": row.timestamp.isoformat() if row.timestamp else None,
                    "mitre_tactic": row.mitre_tactic
                })
            return events
    except Exception as exc:
        logger.error("Failed to retrieve security events: %s", exc)
        raise HTTPException(status_code=500, detail="Database query failed")
