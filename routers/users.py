from fastapi import APIRouter, Depends, Request, HTTPException, BackgroundTasks, Query, Response
from pydantic import BaseModel, Field
from typing import List, Dict, Any, Optional
import logging
import json

# Local imports
from database.service import DatabaseService
from sqlalchemy.ext.asyncio import AsyncSession
from dependencies import get_db

# Use global auth dependencies from services.auth_service
from services.auth_service import get_current_user_id
from services.tenant_context import bind_db_tenant_context, get_requested_org_id, resolve_tenant_context

router = APIRouter(prefix="/user", tags=["Users"])

class SyncHistoryItem(BaseModel):
    raw_prompt: str = Field(..., max_length=10000, description="The content of the prompt")
    task_type: str = Field(..., max_length=100)
    scorecards: Optional[List[Dict[str, Any]]] = Field(None, max_length=10)
    result: Optional[Dict[str, Any]] = None

class SyncHistoryRequest(BaseModel):
    history: List[SyncHistoryItem] = Field(..., max_length=50, description="Max 50 history items per sync to prevent DoS")

@router.post("/sync-offline-history")
async def sync_offline_history(
    request: SyncHistoryRequest,
    req: Request,
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db)
):
    """
    Synchronizes locally generated prompts into the user's new authenticated account.
    """
    tenant = await resolve_tenant_context(db, user_id=current_user_id, requested_org_id=get_requested_org_id(req))
    await bind_db_tenant_context(db, tenant)
    
    db_service = DatabaseService(db)
    synced_count = 0
    try:
        for item in request.history:
            req_data = {
                "raw_prompt": item.raw_prompt,
                "task_type": item.task_type,
                "scorecards": item.scorecards
            }
            res_data = item.result or {}
            if res_data:
                await db_service.save_prompt_analysis(
                    req_data,
                    res_data,
                    user_id=current_user_id,
                    tenant_key=str(tenant.org_id)
                )
                synced_count += 1

        return {"status": "success", "synced_count": synced_count}
    except HTTPException:
        # CT-2: Re-raise HTTPException so cross-tenant 403s are never swallowed
        raise
    except Exception:
        logging.getLogger(__name__).exception(
            "sync_offline_history failed for user_id=%s", current_user_id
        )
        raise HTTPException(status_code=500, detail="Failed to sync history. Please try again.")

@router.get("/analyses")
async def get_user_analyses(
    # CT-1: Enforce a hard cap on limit to prevent unbounded DB scans.
    limit: int = Query(default=20, ge=1, le=200, description="Number of analyses to return (max 200)"),
    request: Request = None,  # CT-4: kept Optional only for backwards compat; FastAPI always injects it
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db)
):
    """Get analyses for the authenticated user."""
    try:
        tenant = await resolve_tenant_context(db, user_id=current_user_id, requested_org_id=get_requested_org_id(request))
        await bind_db_tenant_context(db, tenant)
        db_service = DatabaseService(db)
        analyses = await db_service.get_user_analyses(current_user_id, limit, org_id=tenant.org_id)

        return {
            "analyses": [
                {
                    "id": analysis.id,
                    "raw_prompt": analysis.raw_prompt[:100] + "..." if len(analysis.raw_prompt) > 100 else analysis.raw_prompt,
                    "task_type": analysis.task_type,
                    "score": analysis.scorecards[0]["total_score"] if analysis.scorecards else None,
                    "created_at": analysis.created_at.isoformat()
                }
                for analysis in analyses
            ]
        }
    except HTTPException:
        # CT-2: Propagate 403/404 from DB/tenant layer — never replace with 500
        raise
    except Exception as e:
        logging.getLogger(__name__).error("Error retrieving user analyses for user_id=%s", current_user_id, exc_info=True)
        raise HTTPException(status_code=500, detail="Error retrieving analyses")

@router.get("/me/devices")
async def get_my_devices(
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db)
):
    """List all registered devices for the current user."""
    from database.models import UserDevice
    from sqlalchemy import select
    try:
        stmt = select(UserDevice).where(UserDevice.user_id == current_user_id, UserDevice.is_revoked == False)
        result = await db.execute(stmt)
        devices = result.scalars().all()
        return {
            "devices": [
                {
                    "device_id": d.device_id,
                    "client_version": d.client_version,
                    "last_seen_at": d.last_seen_at.isoformat() if d.last_seen_at else None,
                    "created_at": d.created_at.isoformat() if d.created_at else None
                }
                for d in devices
            ]
        }
    except Exception as e:
        logging.getLogger(__name__).error("Error retrieving devices", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to retrieve devices")

@router.delete("/me/devices/{device_id}")
async def revoke_device(
    device_id: str,
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db)
):
    """Revoke a specific device, invalidating its sessions and refresh tokens."""
    from database.models import UserDevice
    from sqlalchemy import select
    from services.secure_token_store import get_secure_token_store
    
    try:
        stmt = select(UserDevice).where(UserDevice.user_id == current_user_id, UserDevice.device_id == device_id)
        result = await db.execute(stmt)
        device = result.scalars().first()
        
        if not device:
            raise HTTPException(status_code=404, detail="Device not found")
            
        device.is_revoked = True
        await db.commit()
        
        # Also revoke active refresh token family for this device
        try:
            store = get_secure_token_store()
            await store.revoke_device(user_id=str(current_user_id), fingerprint=device_id)
        except Exception as e:
            logging.getLogger(__name__).warning("Failed to revoke token family for device %s: %s", device_id, e)
            
        return {"status": "success", "message": "Device revoked successfully"}
    except HTTPException:
        raise
    except Exception as e:
        logging.getLogger(__name__).error("Error revoking device", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to revoke device")

@router.get("/analytics")
async def get_user_analytics(
    request: Request,
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db)
):
    """Get analytics for the authenticated user."""
    try:
        tenant = await resolve_tenant_context(db, user_id=current_user_id, requested_org_id=get_requested_org_id(request))
        await bind_db_tenant_context(db, tenant)
        db_service = DatabaseService(db)
        analytics = await db_service.get_analytics_data(user_id=current_user_id, org_id=tenant.org_id)
        feedback_stats = await db_service.get_user_feedback_stats(current_user_id, org_id=tenant.org_id)

        return {
            "analytics": analytics,
            "feedback_stats": feedback_stats
        }
    except HTTPException:
        # CT-2: Propagate 403/404 from DB/tenant layer — never replace with 500
        raise
    except Exception as e:
        logging.getLogger(__name__).error("Error retrieving user analytics for user_id=%s", current_user_id, exc_info=True)
        raise HTTPException(status_code=500, detail="Error retrieving analytics")

@router.delete("/me/delete")
async def delete_user_account(
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db)
):
    """
    GDPR Article 17 — Right to Erasure.

    Full deletion sequence (order is intentional — fail-hard on Redis purge):
      1. GDPRDeletionService: revoke all refresh tokens + purge Redis auth keys
         (user cannot authenticate after this step even if DB deletion fails)
      2. DB anonymization: nullify user_id on prompts/feedback, hard-delete User row
      3. Subprocessor notification record written to Redis for DPO team
      4. Signed erasure certificate returned in response body
    """
    logger = logging.getLogger(__name__)
    uid_str = str(current_user_id)

    # Step 1: Purge Redis auth state (tokens, sessions, MFA keys).
    # GDPRDeletionService raises RuntimeError on Redis failure — the certificate
    # must NOT be issued if auth keys cannot be purged (GDPR Art. 17 compliance).
    try:
        from services.compliance_engine import get_gdpr_deletion_service
        gdpr_svc = get_gdpr_deletion_service()
        certificate = await gdpr_svc.delete_auth_data_and_certify(uid_str, key_version="v2")
    except RuntimeError as exc:
        logger.error("GDPR erasure failed at Redis purge stage for user_id=%s: %s", current_user_id, exc)
        raise HTTPException(
            status_code=500,
            detail="Account deletion incomplete: authentication data could not be purged. "
                   "Please try again or contact support.",
        )
    except Exception as exc:
        logger.error("GDPR erasure unexpected error user_id=%s: %s", current_user_id, exc, exc_info=True)
        raise HTTPException(status_code=500, detail="Error during account deletion. Please contact support.")

    # Step 2: Anonymize DB records and hard-delete User row.
    # CT-3: Bind tenant RLS context so PostgreSQL row-level security is enforced
    # during the delete query — prevents cross-tenant row deletion.
    try:
        tenant = await resolve_tenant_context(db, user_id=current_user_id, requested_org_id=None)
        await bind_db_tenant_context(db, tenant)
        db_service = DatabaseService(db)
        success = await db_service.delete_user_account(current_user_id)
        if not success:
            # Redis already purged — partial deletion. Log for manual remediation.
            logger.error(
                "GDPR partial deletion: Redis purged but DB user not found user_id=%s cert_id=%s",
                current_user_id, certificate.get("certificate_id", "unknown"),
            )
            raise HTTPException(status_code=404, detail="User not found")
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(
            "GDPR erasure DB anonymization failed user_id=%s cert_id=%s: %s",
            current_user_id, certificate.get("certificate_id", "unknown"), exc, exc_info=True,
        )
        raise HTTPException(status_code=500, detail="Error anonymizing account data. Please contact support.")

    logger.info(
        "GDPR erasure complete user_id=%s cert_id=%s",
        current_user_id, certificate.get("certificate_id", "unknown"),
    )
    return {
        "status": "success",
        "message": "Account deleted and data anonymized per GDPR Art. 17",
        "erasure_certificate_id": certificate.get("certificate_id"),
        "erased_at": certificate.get("timestamp"),
    }



# ── Subscription Status (Req 10: P1) ──────────────────────────────────────────
# Used by:
#   - VS Code extension on activate, login success, WebSocket reconnect, plan upgrade
#   - Frontend billing polling loop (post-payment confirmation)
#   - Webview feature gate rendering
#
# Security: JWT-authenticated. Returns only the calling user's own subscription.
# Backend is the authoritative source of truth — UI cannot fake plan status.
# ────────────────────────────────────────────────────────────────�[...]

@router.get("/subscription")
async def get_subscription(
    response: Response,
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """
    Return the current user's subscription status.

    Response fields:
      plan          – human-readable plan name (e.g. "Pro")
      plan_code     – canonical plan identifier (e.g. "pro")
      is_pro        – true if plan has paid features enabled
      quota_used    – messages consumed this billing cycle
      quota_limit   – monthly message cap for this plan
      billing_provider – "razorpay" | "stripe" | null (free plans)
      next_renewal  – ISO-8601 timestamp or null

    This endpoint is intentionally lightweight and can be polled at 1 req/sec
    without DB pressure (plan cache is Redis-backed via invalidate_plan_cache).
    """
    from sqlalchemy import select
    from database.models import Subscription, Plan

    try:
        # Resolve subscription with plan join
        result = await db.execute(
            select(Subscription, Plan)
            .join(Plan, Subscription.plan_id == Plan.id, isouter=True)
            .where(Subscription.user_id == current_user_id)
            .limit(1)
        )
        row = result.first()

        if row is None:
            # No subscription yet — return free tier defaults
            return {
                "plan": "Free",
                "plan_code": "free",
                "is_pro": False,
                "quota_used": 0,
                "quota_limit": 50,
                "billing_provider": None,
                "next_renewal": None,
                "subscription_version": 0,
            }

        sub, plan = row

        plan_code = plan.code if plan else "free"
        plan_name = plan.name if plan else "Free"

        # Normalize legacy DB codes (e.g. "professional" → "pro")
        from services.plan_config import plan_from_db_code, get_plan_limits
        canonical_code = plan_from_db_code(plan_code)
        limits = get_plan_limits(canonical_code)

        is_pro = canonical_code not in ("free",)

        next_renewal_iso = None
        if getattr(sub, "period_end", None):
            next_renewal_iso = sub.period_end.isoformat()

        # Inject version into response header (for ISSUE-13)
        response.headers["X-Subscription-Version"] = str(int(getattr(sub, "subscription_version", 0) or 0))

        return {
            "plan": plan_name,
            "plan_code": canonical_code,
            "is_pro": is_pro,
            "quota_used": getattr(sub, "quota_used", 0) or 0,
            "quota_limit": limits.messages_per_month if hasattr(limits, "messages_per_month") else limits.monthly_credits,
            "billing_provider": getattr(sub, "payment_provider", None),
            "next_renewal": next_renewal_iso,
            "subscription_version": int(getattr(sub, "subscription_version", 0) or 0),
        }

    except HTTPException:
        raise
    except Exception:
        logging.getLogger(__name__).exception(
            "get_subscription failed for user_id=%s", current_user_id
        )
        raise HTTPException(status_code=500, detail="Failed to retrieve subscription")

    
