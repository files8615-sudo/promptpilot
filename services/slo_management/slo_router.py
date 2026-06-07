"""
SLO Management FastAPI Router
"""
import logging
from typing import Optional

from fastapi import APIRouter, Depends, Query
from dependencies import get_db, get_redis, require_admin, require_role

log = logging.getLogger(__name__)
router = APIRouter(prefix="/slo", tags=["slo-management"])


@router.get("/dashboard")
async def slo_dashboard(
    _=Depends(require_role("analyst")),
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    from services.slo_management.slo_service import SLOManagementService
    svc = SLOManagementService(redis, db)
    return await svc.get_slo_dashboard()


@router.get("/error-budgets")
async def error_budget_report(
    _=Depends(require_role("analyst")),
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    from services.slo_management.slo_service import SLOManagementService
    svc = SLOManagementService(redis, db)
    return await svc.get_error_budget_report()


@router.get("/compliance/{month}")
async def compliance_report(
    month: str,
    _=Depends(require_admin),
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    from services.slo_management.slo_service import SLOManagementService
    svc = SLOManagementService(redis, db)
    return await svc.export_compliance_report(month)


@router.post("/snapshot")
async def take_slo_snapshot(
    _=Depends(require_admin),
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    from services.slo_management.slo_service import SLOManagementService
    svc = SLOManagementService(redis, db)
    await svc.persist_snapshot()
    return {"status": "snapshot_taken"}
