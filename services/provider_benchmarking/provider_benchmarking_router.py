"""
Provider Benchmarking FastAPI Router
"""
import logging

from fastapi import APIRouter, Depends, Query
from dependencies import get_db, get_redis, require_role, require_admin

log = logging.getLogger(__name__)
router = APIRouter(prefix="/providers", tags=["provider-benchmarking"])


@router.get("/scorecards")
async def all_scorecards(
    hours: int = Query(24, ge=1, le=168),
    _=Depends(require_role("analyst")),
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    from services.provider_benchmarking.provider_benchmarking_service import ProviderBenchmarkingService
    svc = ProviderBenchmarkingService(redis, db)
    cards = await svc.rank_all_providers(hours)
    return {"period_hours": hours, "providers": [c.__dict__ for c in cards]}


@router.get("/scorecards/{provider}/{model}")
async def scorecard(
    provider: str,
    model: str,
    hours: int = Query(24, ge=1, le=168),
    _=Depends(require_role("analyst")),
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    from services.provider_benchmarking.provider_benchmarking_service import ProviderBenchmarkingService
    from fastapi import HTTPException
    svc = ProviderBenchmarkingService(redis, db)
    card = await svc.generate_scorecard(provider, model, hours)
    if not card:
        raise HTTPException(status_code=404, detail="No data")
    return card.__dict__


@router.get("/negotiation/{provider}")
async def negotiation_report(
    provider: str,
    _=Depends(require_admin),
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    from services.provider_benchmarking.provider_benchmarking_service import ProviderBenchmarkingService
    svc = ProviderBenchmarkingService(redis, db)
    return await svc.get_negotiation_report(provider)


@router.get("/weights")
async def dynamic_weights(
    _=Depends(require_role("developer")),
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    from services.provider_benchmarking.provider_benchmarking_service import ProviderBenchmarkingService
    svc = ProviderBenchmarkingService(redis, db)
    return {"weights": await svc.get_dynamic_weights()}
