from fastapi import APIRouter, Depends, HTTPException, Query
from typing import Dict, Any, List
import logging

from services.maturity.maturity_model import MaturityModel
from services.maturity.subsystem_scorer import get_subsystems
from services.maturity.roadmap_generator import RoadmapGenerator

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/internal/maturity", tags=["maturity"])

def verify_admin(api_key: str = Query(None)):
    import os
    expected = os.getenv("ADMIN_API_KEY", "dev_admin_key")
    if api_key != expected:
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
