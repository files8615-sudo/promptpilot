import logging

from fastapi import APIRouter, Depends, HTTPException
import redis.asyncio as aioredis
from typing import Dict, Any

logger = logging.getLogger(__name__)

from config import get_settings
from services.ops.operational_health import OperationalHealthScorer

router = APIRouter(prefix="/ops/health", tags=["operations"])

async def get_redis():
    settings = get_settings()
    try:
        r = await aioredis.from_url(settings.redis_url)
        yield r
    finally:
        await r.aclose()

@router.get("", response_model=Dict[str, Any])
async def get_operational_health(redis: aioredis.Redis = Depends(get_redis)):
    """
    Returns the comprehensive 0-100 operational health score of the platform.
    """
    scorer = OperationalHealthScorer(redis_client=redis)
    try:
        return await scorer.get_score()
    except Exception:
        logger.exception("Internal error in health endpoint")
        raise HTTPException(status_code=500, detail="Internal server error")
