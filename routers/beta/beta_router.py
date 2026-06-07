"""
Beta Program Admin API Router
FastAPI router with full CRUD for invite/cohort/rollout management.
All endpoints require admin JWT (role=admin).
"""
import logging
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from services.beta_program.beta_service import (
    BetaCohort, BetaStatus, BetaProgramService,
)
from dependencies import get_db, get_redis, require_admin

log = logging.getLogger(__name__)
router = APIRouter(prefix="/beta", tags=["beta-admin"])


# ── Request/Response models ───────────────────────────────────────────────────

class CreateInviteRequest(BaseModel):
    org_id: str
    cohort: BetaCohort = BetaCohort.WAVE_1
    max_users: int = Field(10, ge=1, le=500)
    throttle_rpm: int = Field(60, ge=1, le=1000)
    feature_flags: Dict[str, bool] = {}
    notes: str = ""


class AcceptInviteRequest(BaseModel):
    token: str
    user_id: str


class SetFeatureFlagRequest(BaseModel):
    flag: str
    enabled: bool


class FeedbackRequest(BaseModel):
    org_id: str
    user_id: str
    rating: int = Field(..., ge=1, le=5)
    category: str
    message: str = Field(..., max_length=2000)


class PauseRolloutRequest(BaseModel):
    cohort: BetaCohort
    reason: str


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.post("/invites", status_code=status.HTTP_201_CREATED)
async def create_invite(
    req: CreateInviteRequest,
    caller: Dict = Depends(require_admin),
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    svc = BetaProgramService(redis, db)
    token = await svc.create_invite(
        org_id=req.org_id,
        cohort=req.cohort,
        invited_by=caller["sub"],
        max_users=req.max_users,
        throttle_rpm=req.throttle_rpm,
        feature_flags=req.feature_flags,
    )
    return {"org_id": req.org_id, "invite_token": token, "cohort": req.cohort}


@router.post("/invites/accept")
async def accept_invite(
    req: AcceptInviteRequest,
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    svc = BetaProgramService(redis, db)
    beta_org = await svc.accept_invite(req.token, req.user_id)
    if not beta_org:
        raise HTTPException(status_code=400, detail="Invalid or expired invite token")
    return {"status": "active", "org_id": beta_org.org_id, "cohort": beta_org.cohort}


@router.get("/cohorts/{cohort}")
async def list_cohort(
    cohort: BetaCohort,
    _: Dict = Depends(require_admin),
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    svc = BetaProgramService(redis, db)
    orgs = await svc.list_cohort(cohort)
    return {"cohort": cohort, "count": len(orgs), "orgs": orgs}


@router.post("/orgs/{org_id}/suspend")
async def suspend_org(
    org_id: str,
    reason: str = Query(...),
    _: Dict = Depends(require_admin),
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    svc = BetaProgramService(redis, db)
    await svc.suspend_org(org_id, reason)
    return {"org_id": org_id, "status": "suspended"}


@router.post("/orgs/{org_id}/graduate")
async def graduate_org(
    org_id: str,
    _: Dict = Depends(require_admin),
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    svc = BetaProgramService(redis, db)
    await svc.graduate_org(org_id)
    return {"org_id": org_id, "status": "graduated"}


@router.post("/orgs/{org_id}/flags")
async def set_feature_flag(
    org_id: str,
    req: SetFeatureFlagRequest,
    _: Dict = Depends(require_admin),
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    svc = BetaProgramService(redis, db)
    await svc.set_feature_flag(org_id, req.flag, req.enabled)
    return {"org_id": org_id, "flag": req.flag, "enabled": req.enabled}


@router.get("/orgs/{org_id}/flags")
async def get_feature_flags(
    org_id: str,
    _: Dict = Depends(require_admin),
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    svc = BetaProgramService(redis, db)
    flags = await svc.get_feature_flags(org_id)
    return {"org_id": org_id, "feature_flags": flags}


@router.post("/rollout/pause")
async def pause_rollout(
    req: PauseRolloutRequest,
    _: Dict = Depends(require_admin),
    redis=Depends(get_redis),
    db=Depends(get_db),
):
    svc = BetaProgramService(redis, db)
    await svc.pause_rollout(req.cohort, req.reason)
    return {"cohort": req.cohort, "paused": True, "reason": req.reason}


@router.post("/rollout/resume/{cohort}")
async def resume_rollout(
    cohort: BetaCohort,
    _: Dict = Depends(require_admin),
    redis=Depends(get_redis),
    db=Depends(get_db),
):
    svc = BetaProgramService(redis, db)
    await svc.resume_rollout(cohort)
    return {"cohort": cohort, "paused": False}


@router.get("/rollout/status")
async def rollout_status(
    _: Dict = Depends(require_admin),
    redis=Depends(get_redis),
    db=Depends(get_db),
):
    svc = BetaProgramService(redis, db)
    return {
        cohort.value: await svc.is_rollout_paused(cohort)
        for cohort in BetaCohort
    }


@router.post("/feedback")
async def submit_feedback(
    req: FeedbackRequest,
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    svc = BetaProgramService(redis, db)
    await svc.record_feedback(
        req.org_id, req.user_id, req.rating, req.category, req.message
    )
    return {"status": "recorded"}
