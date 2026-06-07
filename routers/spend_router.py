from fastapi import APIRouter, Depends, HTTPException, Query
from typing import Dict, Any
import logging

from services.cost_intelligence.spend_circuit_breaker import get_spend_circuit_breaker
from services.cost_intelligence.provider_spend_caps import get_provider_spend_caps

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/internal/spend", tags=["spend"])

def verify_admin(api_key: str = Query(None)):
    import os
    expected = os.getenv("ADMIN_API_KEY", "dev_admin_key")
    if api_key != expected:
        raise HTTPException(status_code=403, detail="Unauthorized admin access")

@router.get("/status", dependencies=[Depends(verify_admin)])
async def get_spend_status() -> Dict[str, Any]:
    """Retrieve current global and per-provider spend status."""
    cb = get_spend_circuit_breaker()
    global_status = await cb.get_status()
    
    caps = get_provider_spend_caps()
    provider_status = await caps.get_all_provider_status()
    
    return {
        "global": global_status,
        "providers": provider_status.get("providers", {})
    }

@router.post("/freeze", dependencies=[Depends(verify_admin)])
async def freeze_spend(reason: str = Query("manual_intervention")) -> Dict[str, str]:
    """Manually freeze all spending globally."""
    cb = get_spend_circuit_breaker()
    await cb.manual_freeze(reason)
    return {"status": "success", "message": "Global spend frozen."}

@router.post("/unfreeze", dependencies=[Depends(verify_admin)])
async def unfreeze_spend(reason: str = Query("manual_override")) -> Dict[str, str]:
    """Manually unfreeze all spending globally."""
    cb = get_spend_circuit_breaker()
    await cb.manual_unfreeze(reason)
    return {"status": "success", "message": "Global spend unfrozen."}
