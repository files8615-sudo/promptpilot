from fastapi import APIRouter, Depends, HTTPException, Query
from datetime import datetime
from typing import Optional, List
from sqlalchemy.ext.asyncio import AsyncSession

from dependencies import get_db, require_admin
from services.enterprise_admin import (
    AdminDashboardService, EnterpriseOrganization, AdminUser
)

router = APIRouter(prefix="/api/admin/enterprise", tags=["enterprise_admin"], dependencies=[Depends(require_admin)])


@router.get("/organizations/{org_id}")
async def get_organization(
    org_id: str,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Get organization overview
    
    Returns usage metrics, billing info, and status
    """
    
    overview = await AdminDashboardService.get_organization_overview(db, org_id)
    
    if not overview:
        raise HTTPException(status_code=404, detail="Organization not found")
    
    return overview


@router.post("/organizations/{org_id}/update-limit")
async def update_usage_limit(
    org_id: str,
    monthly_limit: int,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Update organization's monthly token usage limit
    """
    
    await AdminDashboardService.update_usage_limit(db, org_id, monthly_limit)
    
    return {
        "org_id": org_id,
        "monthly_limit": monthly_limit,
        "updated_at": datetime.now().isoformat(),
    }


@router.post("/organizations/{org_id}/suspend")
async def suspend_organization(
    org_id: str,
    reason: str,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Suspend organization for non-payment or abuse
    
    Requires: super_admin role
    """
    
    await AdminDashboardService.suspend_organization(db, org_id, reason)
    
    return {
        "org_id": org_id,
        "status": "suspended",
        "reason": reason,
        "suspended_at": datetime.now().isoformat(),
    }


@router.get("/organizations/{org_id}/users")
async def get_organization_users(
    org_id: str,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Get all admin users for organization
    """
    
    users = await AdminDashboardService.get_admin_users(db, org_id)
    
    return {
        "org_id": org_id,
        "total_users": len(users),
        "users": users,
    }


@router.post("/organizations/{org_id}/users")
async def invite_admin_user(
    org_id: str,
    email: str,
    full_name: str,
    role: str = "member",
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Invite new admin user to organization
    
    Roles: owner, admin, billing_admin, member
    """
    
    if role not in ["owner", "admin", "billing_admin", "member"]:
        raise HTTPException(status_code=400, detail="Invalid role")
    
    result = await AdminDashboardService.create_admin_user(
        db, org_id, email, full_name, role
    )
    
    return result


@router.get("/organizations/{org_id}/alerts")
async def get_organization_alerts(
    org_id: str,
    limit: int = Query(50, ge=10, le=500),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Get active alerts for organization
    """
    
    alerts = await AdminDashboardService.get_alerts(db, org_id, limit)
    
    return {
        "org_id": org_id,
        "total_alerts": len(alerts),
        "alerts": alerts,
    }


@router.post("/organizations/{org_id}/alerts")
async def create_alert(
    org_id: str,
    alert_type: str,
    severity: str,
    title: str,
    description: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Create manual alert for organization
    
    Alert types: usage_limit, cost_spike, api_failure, auth_failure, abuse
    Severity: info, warning, critical
    """
    
    alert_id = await AdminDashboardService.create_alert(
        db=db,
        org_id=org_id,
        alert_type=alert_type,
        severity=severity,
        title=title,
        description=description,
    )
    
    return {
        "alert_id": alert_id,
        "org_id": org_id,
        "status": "created",
    }


@router.get("/organizations/{org_id}/usage-trends")
async def get_usage_trends(
    org_id: str,
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Get usage trend data for charts
    """
    
    trends = await AdminDashboardService.get_usage_trends(db, org_id, days)
    
    return {
        "org_id": org_id,
        "period_days": days,
        "trends": trends,
    }


@router.get("/organizations/{org_id}/export")
async def export_organization_data(
    org_id: str,
    export_types: str = Query("billing,users,audit_logs"),  # comma-separated
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Export organization data for compliance or analysis
    
    Export types: billing, users, api_keys, audit_logs
    """
    
    types = [t.strip() for t in export_types.split(",")]
    
    valid_types = {"billing", "users", "api_keys", "audit_logs"}
    if not all(t in valid_types for t in types):
        raise HTTPException(status_code=400, detail="Invalid export type")
    
    export_data = await AdminDashboardService.export_organization_data(
        db, org_id, types
    )
    
    return export_data


@router.get("/dashboard/summary")
async def get_admin_dashboard_summary(
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Get summary dashboard for all organizations
    
    Requires: super_admin role
    """
    
    from sqlalchemy import select, func
    
    # Total organizations
    org_count_query = select(func.count(EnterpriseOrganization.id))
    org_count_result = await db.execute(org_count_query)
    total_orgs = org_count_result.scalar() or 0
    
    # Active organizations
    active_org_query = select(func.count(EnterpriseOrganization.id)).where(
        EnterpriseOrganization.is_active == 1,
        EnterpriseOrganization.is_suspended == 0,
    )
    active_org_result = await db.execute(active_org_query)
    active_orgs = active_org_result.scalar() or 0
    
    # Suspended organizations
    suspended_query = select(func.count(EnterpriseOrganization.id)).where(
        EnterpriseOrganization.is_suspended == 1,
    )
    suspended_result = await db.execute(suspended_query)
    suspended_orgs = suspended_result.scalar() or 0
    
    # Total admin users
    user_count_query = select(func.count(AdminUser.id)).where(
        AdminUser.is_active == 1,
    )
    user_count_result = await db.execute(user_count_query)
    total_admins = user_count_result.scalar() or 0
    
    return {
        "summary": {
            "total_organizations": total_orgs,
            "active_organizations": active_orgs,
            "suspended_organizations": suspended_orgs,
            "total_admin_users": total_admins,
        },
        "generated_at": datetime.now().isoformat(),
    }


@router.get("/dashboard/cost-analysis")
async def get_cost_analysis(
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Get cost analysis across all organizations
    
    Returns top spenders, cost trends, etc
    """
    
    from services.provider_cost_intelligence import ProviderCostTransaction
    from sqlalchemy import select, func, desc
    from datetime import timedelta
    
    cutoff_date = datetime.now() - timedelta(days=days)
    
    # Top spenders
    query = select(
        ProviderCostTransaction.org_id,
        func.sum(ProviderCostTransaction.total_cost).label('total_cost'),
        func.sum(ProviderCostTransaction.total_tokens).label('total_tokens'),
    ).where(
        ProviderCostTransaction.created_at >= cutoff_date,
    ).group_by(
        ProviderCostTransaction.org_id,
    ).order_by(
        desc('total_cost')
    ).limit(20)
    
    result = await db.execute(query)
    top_spenders = result.fetchall()
    
    total_platform_cost = sum(float(row.total_cost or 0) for row in top_spenders)
    
    return {
        "period_days": days,
        "total_platform_cost": round(total_platform_cost, 2),
        "top_spenders": [
            {
                "org_id": row.org_id,
                "cost": round(float(row.total_cost), 2),
                "tokens": row.total_tokens,
                "percent_of_total": round(float(row.total_cost) / max(total_platform_cost, 1) * 100, 2),
            }
            for row in top_spenders
        ],
    }


@router.get("/dashboard/health-check")
async def platform_health_check(
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Get overall platform health status
    """
    
    from services.observability_service import BillingHealthCheck
    
    health_check = BillingHealthCheck()
    status = await health_check.check_all()
    
    return {
        "timestamp": datetime.now().isoformat(),
        "status": "healthy" if all(v for v in status.values()) else "degraded",
        "checks": status,
    }


@router.get("/organizations")
async def list_organizations(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
    tier: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    List all organizations with pagination
    """
    
    from sqlalchemy import select
    
    query = select(EnterpriseOrganization)
    
    if tier:
        query = query.where(EnterpriseOrganization.billing_tier == tier)
    
    query = query.order_by(EnterpriseOrganization.created_at.desc()).offset(skip).limit(limit)
    
    result = await db.execute(query)
    orgs = result.scalars().all()
    
    return {
        "total": len(orgs),
        "skip": skip,
        "limit": limit,
        "organizations": [
            {
                "id": o.id,
                "name": o.name,
                "tier": o.billing_tier,
                "is_active": o.is_active == 1,
                "is_suspended": o.is_suspended == 1,
                "created_at": o.created_at.isoformat(),
            }
            for o in orgs
        ],
    }
