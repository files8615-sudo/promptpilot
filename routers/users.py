from fastapi import APIRouter, Depends, Request, Response, HTTPException, BackgroundTasks, Query
from pydantic import BaseModel
from typing import List, Dict, Any, Optional
import json

# Local imports
from database.service import DatabaseService
from sqlalchemy.ext.asyncio import AsyncSession
from dependencies import get_db

# Use global auth dependencies from services.auth_service
from services.auth_service import get_current_user_id
from services.tenant_context import bind_db_tenant_context, get_requested_org_id, resolve_tenant_context

router = APIRouter(prefix="/user", tags=["Users"])

class SyncHistoryRequest(BaseModel):
    history: List[Dict[str, Any]]

@router.post("/sync-offline-history")
async def sync_offline_history(
    request: SyncHistoryRequest,
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db)
):
    """
    Synchronizes locally generated prompts into the user's new authenticated account.
    """
    db_service = DatabaseService(db)
    synced_count = 0
    try:
        for item in request.history:
            req_data = {k: v for k, v in item.items() if k != "result"}
            res_data = item.get("result", {})
            if res_data:
                await db_service.save_prompt_analysis(req_data, res_data, user_id=current_user_id, tenant_key=None)
                synced_count += 1
                
        return {"status": "success", "synced_count": synced_count}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/analyses")
async def get_user_analyses(
    limit: int = 20,
    request: Request = None,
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
    except Exception as e:
        import logging
        logging.error(f"Error retrieving user analyses: {e}")
        raise HTTPException(status_code=500, detail="Error retrieving analyses")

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
    except Exception as e:
        import logging
        logging.error(f"Error retrieving user analytics: {e}")
        raise HTTPException(status_code=500, detail="Error retrieving analytics")

@router.delete("/me/delete")
async def delete_user_account(
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db)
):
    """
    Delete the user's account and anonymize associated PII data (GDPR Right to be Forgotten).
    """
    try:
        db_service = DatabaseService(db)
        success = await db_service.delete_user_account(current_user_id)
        if not success:
            raise HTTPException(status_code=404, detail="User not found")
        return {"status": "success", "message": "Account deleted and data anonymized"}
    except HTTPException:
        raise
    except Exception as e:
        import logging
        logging.error(f"Error deleting user account: {e}")
        raise HTTPException(status_code=500, detail="Error deleting account")
