from fastapi import APIRouter, Depends, HTTPException, Query, Header
from typing import Dict, Any
import logging
import secrets

from config.settings import get_settings
from services.cost_intelligence.spend_circuit_breaker import get_spend_circuit_breaker
from services.cost_intelligence.provider_spend_caps import get_provider_spend_caps

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/internal/spend", tags=["spend"])


def verify_admin(x_admin_api_key: str = Header(None, alias="X-Admin-API-Key")) -> None:
    """
    Verify admin access via X-Admin-API-Key header (not query param — avoids logging).

    Security hardening (C-2/H-2):
      - Key sourced from Settings only — no os.getenv() fallback with insecure default.
      - Uses secrets.compare_digest() to prevent timing attacks.
      - Fails closed when ADMIN_API_KEY is empty or not configured.
    """
    expected = get_settings().admin_api_key
    # Fail closed: if ADMIN_API_KEY is not configured, block all access.
    if not expected or not x_admin_api_key:
        raise HTTPException(status_code=403, detail="Unauthorized admin access")
    if not secrets.compare_digest(x_admin_api_key, expected):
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
