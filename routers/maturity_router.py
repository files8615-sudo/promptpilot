from fastapi import APIRouter, Depends, HTTPException, Header
from typing import Dict, Any, List
import logging
import secrets

from config.settings import get_settings
from services.maturity.maturity_model import MaturityModel
from services.maturity.subsystem_scorer import get_subsystems
from services.maturity.roadmap_generator import RoadmapGenerator

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/internal/maturity", tags=["maturity"])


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


@router.get("/score", dependencies=[Depends(verify_admin)])
async def get_maturity_score() -> Dict[str, Any]:
    """Calculate the overall platform maturity score."""
    model = MaturityModel(get_subsystems())
    result = await model.evaluate()
    return result


@router.get("/roadmap", dependencies=[Depends(verify_admin)])
async def get_maturity_roadmap() -> Dict[str, Any]:
    """Generate a maturity improvement roadmap."""
    model = MaturityModel(get_subsystems())
    maturity_results = await model.evaluate()

    generator = RoadmapGenerator(maturity_results)
    roadmap = generator.generate()

    return {
        "current_level": maturity_results["overall_level"],
        "roadmap": roadmap
    }
