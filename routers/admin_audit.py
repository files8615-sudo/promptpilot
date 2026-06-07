import json
from datetime import datetime, timedelta, timezone
from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, Field

from dependencies import get_db
from services.admin_audit import (
    AdminAuditService, AdminAuditLog, SensitiveDataAccessLog,
    AccessLog, FailedAuthAttempt
)
from services.auth_service import require_admin_role, security
from auth import verify_token

router = APIRouter(
    prefix="/api/admin/audit",
    tags=["admin_audit"],
    dependencies=[Depends(require_admin_role)],
)

class ApprovalRequest(BaseModel):
    reason_code: str = Field(..., min_length=3, max_length=100)
    comment: Optional[str] = Field(None, max_length=1000)

async def get_admin_payload(credentials: HTTPAuthorizationCredentials = Depends(security)) -> dict:
    if not credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    payload = await verify_token(credentials.credentials)
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    role = (
        payload.get("role")
        or (payload.get("app_metadata") or {}).get("role")
        or ""
    )
    if role not in ("admin", "org_owner"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions. Requires admin or org_owner role.",
        )
    return payload

def verify_admin_scope(payload: dict, required_scope: str) -> None:
    """Verify JWT contains required scope. Denies by default if no scopes claim is present.
    
    SECURITY: A JWT with no scopes claim is treated as having NO permissions,
    regardless of role. This prevents legacy or stripped tokens from bypassing
    scope-based access control (HIGH-2 fix).
    """
    scopes_claim = payload.get("scopes") or payload.get("scope")

    # SECURITY: Deny by default — if no scopes claim exists in the token,
    # access is denied. Tokens without scopes are not considered valid for
    # scope-protected endpoints regardless of role.
    if not scopes_claim:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: token contains no scope claims. Re-authenticate to obtain scoped token.",
        )

    if isinstance(scopes_claim, str):
        scopes = set(scopes_claim.split())
    elif isinstance(scopes_claim, list):
        scopes = set(scopes_claim)
    else:
        scopes = set()

    if required_scope not in scopes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Insufficient scope. Required: {required_scope}",
        )

@router.get("/logs")
async def get_audit_logs(
    admin_user_id: Optional[str] = Query(None),
    resource_type: Optional[str] = Query(None),
    resource_id: Optional[str] = Query(None),
    action_type: Optional[str] = Query(None),
    days: int = Query(30, ge=1, le=365),
    limit: int = Query(1000, ge=10, le=10000),
    db: AsyncSession = Depends(get_db),
    admin_payload: dict = Depends(get_admin_payload),
) -> dict:
    """
    Query admin audit logs
    
    Requires: audit:read permission
    """
    verify_admin_scope(admin_payload, "audit:read")
    
    logs = await AdminAuditService.get_audit_trail(
        db=db,
        admin_user_id=admin_user_id,
        resource_type=resource_type,
        resource_id=resource_id,
        action_type=action_type,
        days=days,
        limit=limit,
    )
    
    return {
        "total_records": len(logs),
        "logs": logs,
        "query_params": {
            "admin_user_id": admin_user_id,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "action_type": action_type,
            "days": days,
        }
    }


@router.get("/logs/by-action")
async def get_logs_by_action_type(
    action_type: str,
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
    admin_payload: dict = Depends(get_admin_payload),
) -> dict:
    """
    Get all logs for a specific action type
    """
    verify_admin_scope(admin_payload, "audit:read")
    
    query = AdminAuditLog.__table__.select().where(
        AdminAuditLog.action_type == action_type,
        AdminAuditLog.created_at >= datetime.now(timezone.utc) - timedelta(days=days),
    ).order_by(AdminAuditLog.created_at.desc())
    
    result = await db.execute(query)
    logs = result.fetchall()
    
    return {
        "action_type": action_type,
        "total_records": len(logs),
        "logs": [dict(log) for log in logs],
    }


@router.get("/logs/risk-analysis")
async def analyze_risk_actions(
    days: int = Query(7, ge=1, le=30),
    db: AsyncSession = Depends(get_db),
    admin_payload: dict = Depends(get_admin_payload),
) -> dict:
    """
    Analyze high-risk admin actions (failures, suspensions, etc)
    """
    verify_admin_scope(admin_payload, "audit:read")
    
    query = AdminAuditLog.__table__.select().where(
        (AdminAuditLog.success == 0) | (AdminAuditLog.action_type.in_(['SUSPEND', 'DELETE', 'EXPORT'])),
        AdminAuditLog.created_at >= datetime.now(timezone.utc) - timedelta(days=days),
    ).order_by(AdminAuditLog.created_at.desc())
    
    result = await db.execute(query)
    logs = result.fetchall()
    
    # Summary statistics
    failed_count = sum(1 for log in logs if log.success == 0)
    suspend_count = sum(1 for log in logs if log.action_type == 'SUSPEND')
    delete_count = sum(1 for log in logs if log.action_type == 'DELETE')
    export_count = sum(1 for log in logs if log.action_type == 'EXPORT')
    
    return {
        "period_days": days,
        "total_risk_actions": len(logs),
        "summary": {
            "failed_actions": failed_count,
            "suspensions": suspend_count,
            "deletions": delete_count,
            "exports": export_count,
        },
        "logs": [dict(log) for log in logs[:100]],  # Top 100
    }


@router.get("/logs/approvals-pending")
async def get_pending_approvals(
    db: AsyncSession = Depends(get_db),
    admin_payload: dict = Depends(get_admin_payload),
) -> dict:
    """
    Get all admin actions pending approval
    """
    verify_admin_scope(admin_payload, "audit:read")
    
    query = AdminAuditLog.__table__.select().where(
        (AdminAuditLog.requires_approval == 1) & 
        (AdminAuditLog.approval_status == None)
    ).order_by(AdminAuditLog.created_at.desc())
    
    result = await db.execute(query)
    logs = result.fetchall()
    
    return {
        "total_pending": len(logs),
        "actions": [dict(log) for log in logs],
    }


@router.post("/logs/{log_id}/approve")
async def approve_action(
    log_id: int,
    approval: ApprovalRequest,
    db: AsyncSession = Depends(get_db),
    admin_payload: dict = Depends(get_admin_payload),
) -> dict:
    """
    Approve a high-risk admin action (requires admin or org_owner role and audit:approve scope).
    """
    verify_admin_scope(admin_payload, "audit:approve")
    
    log = await db.get(AdminAuditLog, log_id)
    if not log:
        raise HTTPException(status_code=404, detail="Log not found")

    # SECURITY (LOW-6): Only allow approval of actions that explicitly require it
    if not log.requires_approval:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This action does not require approval and cannot be processed via this workflow."
        )

    # 1. Immutability
    if log.approval_status == "approved":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This log has already been approved."
        )

    # 2. Dual-Control Enforcement
    admin_username = admin_payload.get("sub")
    if log.admin_user_id == admin_username:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Dual-control policy violation: Admins cannot approve their own actions."
        )

    # 3. Approval Domains
    approval_domains = admin_payload.get("approval_domains") or []
    if "*" not in approval_domains:
        triggering_email = log.admin_email or ""
        if "@" in triggering_email:
            triggering_domain = triggering_email.split("@")[-1].lower()
            if triggering_domain not in [d.lower() for d in approval_domains]:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Approval domain restriction: Admin is not authorized to approve actions for domain '{triggering_domain}'."
                )
        else:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Approval domain restriction: Triggering admin email domain could not be verified."
            )

    log.approval_status = "approved"
    log.approval_by_user_id = admin_username
    log.approval_timestamp = datetime.now(timezone.utc)

    # 4. Reason Logging inside the JSON column
    after_state = log.after_state or {}
    if isinstance(after_state, str):
        try:
            after_state = json.loads(after_state)
        except Exception:
            after_state = {}
    
    after_state["approval_metadata"] = {
        "reason_code": approval.reason_code,
        "comment": approval.comment,
        "approved_by": admin_username,
        "approved_at": log.approval_timestamp.isoformat()
    }
    log.after_state = after_state

    await db.commit()

    return {
        "log_id": log_id,
        "status": "approved",
        "approved_by": admin_username,
        "approved_at": log.approval_timestamp,
        "reason_code": approval.reason_code,
        "comment": approval.comment
    }


@router.get("/data-access")
async def get_sensitive_data_access_logs(
    admin_user_id: Optional[str] = Query(None),
    data_type: Optional[str] = Query(None),
    resource_type: Optional[str] = Query(None),
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
    admin_payload: dict = Depends(get_admin_payload),
) -> dict:
    """
    Query sensitive data access logs (PII, payment info, etc)
    """
    verify_admin_scope(admin_payload, "audit:read")
    
    query = SensitiveDataAccessLog.__table__.select().where(
        SensitiveDataAccessLog.created_at >= datetime.now(timezone.utc) - timedelta(days=days)
    )
    
    if admin_user_id:
        query = query.where(SensitiveDataAccessLog.admin_user_id == admin_user_id)
    if data_type:
        query = query.where(SensitiveDataAccessLog.data_type == data_type)
    if resource_type:
        query = query.where(SensitiveDataAccessLog.resource_type == resource_type)
    
    query = query.order_by(SensitiveDataAccessLog.created_at.desc())
    
    result = await db.execute(query)
    logs = result.fetchall()
    
    return {
        "total_records": len(logs),
        "logs": [dict(log) for log in logs],
        "filters": {
            "admin_user_id": admin_user_id,
            "data_type": data_type,
            "resource_type": resource_type,
            "days": days,
        }
    }


@router.get("/access-logs")
async def get_admin_access_logs(
    admin_user_id: Optional[str] = Query(None),
    days: int = Query(7, ge=1, le=90),
    db: AsyncSession = Depends(get_db),
    admin_payload: dict = Depends(get_admin_payload),
) -> dict:
    """
    Get admin panel login/logout logs
    """
    verify_admin_scope(admin_payload, "audit:read")
    
    query = AccessLog.__table__.select().where(
        AccessLog.login_time >= datetime.now(timezone.utc) - timedelta(days=days)
    )
    
    if admin_user_id:
        query = query.where(AccessLog.admin_user_id == admin_user_id)
    
    query = query.order_by(AccessLog.login_time.desc())
    
    result = await db.execute(query)
    logs = result.fetchall()
    
    return {
        "total_sessions": len(logs),
        "logs": [dict(log) for log in logs],
        "summary": {
            "active_admins": len(set(log.admin_user_id for log in logs)),
            "mfa_verified_pct": (
                sum(1 for log in logs if log.mfa_verified) / max(len(logs), 1) * 100
            ),
        }
    }


@router.get("/failed-auth")
async def get_failed_auth_attempts(
    request_ip: Optional[str] = Query(None),
    admin_email: Optional[str] = Query(None),
    hours: int = Query(24, ge=1, le=168),
    db: AsyncSession = Depends(get_db),
    admin_payload: dict = Depends(get_admin_payload),
) -> dict:
    """
    Get failed authentication attempts for security analysis
    """
    verify_admin_scope(admin_payload, "audit:read")
    
    query = FailedAuthAttempt.__table__.select().where(
        FailedAuthAttempt.created_at >= datetime.now(timezone.utc) - timedelta(hours=hours)
    )
    
    if request_ip:
        query = query.where(FailedAuthAttempt.request_ip == request_ip)
    if admin_email:
        query = query.where(FailedAuthAttempt.admin_email == admin_email)
    
    query = query.order_by(FailedAuthAttempt.created_at.desc())
    
    result = await db.execute(query)
    logs = result.fetchall()
    
    # Identify suspicious patterns
    suspicious_ips = {}
    for log in logs:
        if log.request_ip not in suspicious_ips:
            suspicious_ips[log.request_ip] = 0
        suspicious_ips[log.request_ip] += 1
    
    return {
        "total_failed_attempts": len(logs),
        "logs": [dict(log) for log in logs],
        "suspicious_ips": {
            ip: count for ip, count in suspicious_ips.items() 
            if count >= 5
        },
        "period_hours": hours,
    }


@router.get("/export-logs")
async def get_export_logs(
    admin_user_id: Optional[str] = Query(None),
    export_type: Optional[str] = Query(None),
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
    admin_payload: dict = Depends(get_admin_payload),
) -> dict:
    """
    Get data export audit logs
    """
    verify_admin_scope(admin_payload, "audit:read")
    
    from services.admin_audit import AuditExportLog
    
    query = AuditExportLog.__table__.select().where(
        AuditExportLog.created_at >= datetime.now(timezone.utc) - timedelta(days=days)
    )
    
    if admin_user_id:
        query = query.where(AuditExportLog.admin_user_id == admin_user_id)
    if export_type:
        query = query.where(AuditExportLog.export_type == export_type)
    
    query = query.order_by(AuditExportLog.created_at.desc())
    
    result = await db.execute(query)
    logs = result.fetchall()
    
    return {
        "total_exports": len(logs),
        "logs": [dict(log) for log in logs],
        "summary": {
            "total_records_exported": sum(log.record_count for log in logs),
            "export_types": list(set(log.export_type for log in logs)),
        }
    }


@router.get("/compliance-report")
async def generate_compliance_report(
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
    admin_payload: dict = Depends(get_admin_payload),
) -> dict:
    """
    Generate compliance report with audit summary
    """
    verify_admin_scope(admin_payload, "audit:read")
    
    # Get all audit logs for period
    query = AdminAuditLog.__table__.select().where(
        AdminAuditLog.created_at >= datetime.now(timezone.utc) - timedelta(days=days)
    )
    
    result = await db.execute(query)
    all_logs = result.fetchall()
    
    return {
        "report_period_days": days,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "summary": {
            "total_actions": len(all_logs),
            "successful_actions": sum(1 for log in all_logs if log.success == 1),
            "failed_actions": sum(1 for log in all_logs if log.success == 0),
            "success_rate": (
                sum(1 for log in all_logs if log.success == 1) / max(len(all_logs), 1) * 100
            ),
        },
        "by_action_type": {
            action: sum(1 for log in all_logs if log.action_type == action)
            for action in set(log.action_type for log in all_logs)
        },
        "by_admin": {
            admin: sum(1 for log in all_logs if log.admin_email == admin)
            for admin in set(log.admin_email for log in all_logs)
        },
        "high_risk_actions": [
            dict(log) for log in all_logs 
            if log.action_type in ['DELETE', 'SUSPEND', 'EXPORT'] or log.success == 0
        ][:50],
    }
