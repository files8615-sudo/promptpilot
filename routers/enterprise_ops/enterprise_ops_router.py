"""
Enterprise Ops Router — FastAPI
All endpoints require at minimum billing or admin role.
"""
import logging
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, EmailStr, Field

from services.enterprise_ops.enterprise_ops_service import (
    EnterpriseOpsService, OrgPlan, RBACRole,
)
from dependencies import get_db, get_redis, require_admin, require_role, require_mfa

log = logging.getLogger(__name__)
router = APIRouter(prefix="/enterprise", tags=["enterprise"])


# ── Models ────────────────────────────────────────────────────────────────────

class OnboardRequest(BaseModel):
    org_name: str
    plan: OrgPlan
    contract_value_usd: float = Field(..., gt=0)
    contract_months: int = Field(12, ge=1, le=60)
    owner_email: EmailStr
    seat_count: int = Field(5, ge=1, le=10000)
    spend_limit_usd: Optional[float] = None
    sla_tier: str = "standard"


class AssignRoleRequest(BaseModel):
    user_id: str
    role: RBACRole


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.post("/orgs", status_code=status.HTTP_201_CREATED)
async def onboard(
    req: OnboardRequest,
    caller: Dict = Depends(require_admin),
    mfa: Dict = Depends(require_mfa),
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    svc = EnterpriseOpsService(redis, db)
    result = await svc.onboard_enterprise(
        org_name=req.org_name,
        plan=req.plan,
        contract_value_usd=req.contract_value_usd,
        contract_months=req.contract_months,
        owner_email=req.owner_email,
        seat_count=req.seat_count,
        spend_limit_usd=req.spend_limit_usd,
        sla_tier=req.sla_tier,
    )
    return result


@router.post("/orgs/{org_id}/roles")
async def assign_role(
    org_id: str,
    req: AssignRoleRequest,
    caller: Dict = Depends(require_admin),
    mfa: Dict = Depends(require_mfa),
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    svc = EnterpriseOpsService(redis, db)
    await svc.assign_role(org_id, req.user_id, req.role, caller["sub"])
    return {"org_id": org_id, "user_id": req.user_id, "role": req.role}


@router.get("/orgs/{org_id}/billing/export.csv")
async def billing_export_csv(
    org_id: str,
    month: str = Query(..., regex=r"^\d{4}-\d{2}$"),
    caller: Dict = Depends(require_role("billing")),
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    svc = EnterpriseOpsService(redis, db)
    csv_data = await svc.export_billing_csv(org_id, month)
    return Response(
        content=csv_data,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=billing_{org_id}_{month}.csv"},
    )


@router.get("/orgs/{org_id}/audit/export.csv")
async def audit_export_csv(
    org_id: str,
    days: int = Query(30, ge=1, le=365),
    caller: Dict = Depends(require_role("admin")),
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    svc = EnterpriseOpsService(redis, db)
    csv_data = await svc.export_audit_log_csv(org_id, days)
    return Response(
        content=csv_data,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=audit_{org_id}_{days}d.csv"},
    )


@router.get("/orgs/{org_id}/forecast")
async def usage_forecast(
    org_id: str,
    caller: Dict = Depends(require_role("analyst")),
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    svc = EnterpriseOpsService(redis, db)
    return await svc.forecast_monthly_spend(org_id)


@router.get("/orgs/{org_id}/analytics")
async def org_analytics(
    org_id: str,
    caller: Dict = Depends(require_role("analyst")),
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    svc = EnterpriseOpsService(redis, db)
    return await svc.get_org_analytics(org_id)


@router.get("/contracts/expiring")
async def expiring_contracts(
    days: int = Query(30, ge=1, le=180),
    caller: Dict = Depends(require_admin),
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    svc = EnterpriseOpsService(redis, db)
    contracts = await svc.get_contracts_expiring_soon(days)
    return {"count": len(contracts), "contracts": contracts}
