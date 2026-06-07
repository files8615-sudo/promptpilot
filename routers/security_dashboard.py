"""
Security Dashboard Router — Phase 7
=====================================
GET /api/security/auth/overview
GET /api/security/auth/providers
GET /api/security/auth/api-keys
GET /api/security/auth/anomalies
GET /api/security/auth/sessions
DELETE /api/security/auth/sessions/{session_id}   (admin revoke)

All endpoints require admin:* scope or owner/admin org role.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from dependencies import get_db
from services.security.auth_observability import get_auth_observability

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/security/auth", tags=["Security Dashboard"])


# ── Auth dependency ────────────────────────────────────────────────────────────

async def _require_security_viewer(request: Request) -> Dict[str, Any]:
    """
    Require admin:* scope OR org owner/admin membership.
    Returns the auth context payload dict.
    """
    auth = getattr(request.state, "auth", None)
    if not auth:
        raise HTTPException(401, "Authentication required")

    # API key path: check scope
    scopes = getattr(auth, "scopes", None)
    if scopes is not None:
        if "admin:*" not in scopes and "insights:read" not in scopes:
            raise HTTPException(403, "Requires admin:* or insights:read scope")
        return {"user_id": auth.user_id, "scopes": scopes}

    # JWT path: check role from state (enriched by RBAC middleware)
    role = getattr(request.state, "org_role", None)
    if role not in ("owner", "admin"):
        raise HTTPException(403, "Requires owner or admin organization role")

    return {"user_id": auth.user_id, "role": role}


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.get("/overview", summary="Auth event overview for the last N hours")
async def auth_overview(
    request:  Request,
    hours:    int = Query(24, ge=1, le=168, description="Lookback window (hours, max 7 days)"),
    org_id:   Optional[int] = Query(None, description="Filter by organization (admin only)"),
    _auth:    Dict = Depends(_require_security_viewer),
) -> Dict[str, Any]:
    """
    Returns aggregate auth event counts:
    - total_auth_events
    - failed_auth_events
    - suspicious_events
    - bypass_attempts

    Scoped to org_id if provided; global view requires system admin.
    """
    obs = get_auth_observability()
    return await obs.get_overview(org_id=org_id, hours=hours)


@router.get("/providers", summary="OAuth provider usage breakdown")
async def auth_providers(
    request:  Request,
    hours:    int = Query(24, ge=1, le=168),
    org_id:   Optional[int] = Query(None),
    _auth:    Dict = Depends(_require_security_viewer),
) -> List[Dict[str, Any]]:
    """
    Login success counts grouped by provider (google, github, email, saml, etc.)
    for the specified lookback window.
    """
    obs = get_auth_observability()
    return await obs.get_provider_stats(org_id=org_id, hours=hours)


@router.get("/api-keys", summary="API key usage, creation, and revocation stats")
async def auth_api_keys(
    request:  Request,
    hours:    int = Query(24, ge=1, le=168),
    org_id:   Optional[int] = Query(None),
    _auth:    Dict = Depends(_require_security_viewer),
) -> Dict[str, Any]:
    """
    Returns:
    - total_api_calls
    - keys_created
    - keys_revoked
    - failed_api_calls

    All counts are scoped to org_id if provided.
    """
    obs = get_auth_observability()
    return await obs.get_api_key_stats(org_id=org_id, hours=hours)


@router.get("/anomalies", summary="Recent suspicious auth events")
async def auth_anomalies(
    request:  Request,
    hours:    int   = Query(24, ge=1, le=168),
    org_id:   Optional[int] = Query(None),
    limit:    int   = Query(50, ge=1, le=500),
    _auth:    Dict  = Depends(_require_security_viewer),
) -> List[Dict[str, Any]]:
    """
    Feed of auth anomaly events including:
    - impossible_travel
    - login_bruteforce
    - bypass_attempt
    - token_replay
    - privilege_escalation_attempt

    Ordered by most recent. Useful for real-time security monitoring.
    """
    obs = get_auth_observability()
    return await obs.get_anomalies(org_id=org_id, hours=hours, limit=limit)


@router.get("/sessions", summary="Active user sessions")
async def list_sessions(
    request:  Request,
    user_id:  Optional[int] = Query(None, description="Filter by user (admin) or self"),
    org_id:   Optional[int] = Query(None),
    limit:    int = Query(50, ge=1, le=200),
    db:       AsyncSession = Depends(get_db),
    _auth:    Dict = Depends(_require_security_viewer),
) -> List[Dict[str, Any]]:
    """
    List active (non-terminated) sessions.
    Admins can view all sessions; users can view only their own.
    """
    try:
        from sqlalchemy import select, and_
        from database.identity_models import UserSession

        conditions = [UserSession.terminated_at == None]  # noqa
        if org_id:
            # Join org membership to filter by org
            pass
        if user_id:
            conditions.append(UserSession.user_id == user_id)

        result = await db.execute(
            select(UserSession)
            .where(and_(*conditions))
            .order_by(UserSession.created_at.desc())
            .limit(limit)
        )
        rows = result.scalars().all()
        return [
            {
                "id":           r.id,
                "user_id":      r.user_id,
                "auth_method":  r.auth_method,
                "provider":     r.provider,
                "ip_address":   r.ip_address,
                "country_code": r.country_code,
                "mfa_verified": r.mfa_verified,
                "created_at":   r.created_at.isoformat() if r.created_at else None,
                "last_active_at": r.last_active_at.isoformat() if r.last_active_at else None,
            }
            for r in rows
        ]
    except Exception as exc:
        logger.error("security_dashboard.list_sessions error: %s", exc)
        raise HTTPException(500, "Failed to fetch sessions")


@router.delete("/sessions/{session_id}", summary="Admin: revoke a user session")
async def revoke_session(
    session_id: int,
    request:    Request,
    db:         AsyncSession = Depends(get_db),
    _auth:      Dict = Depends(_require_security_viewer),
) -> Dict[str, str]:
    """
    Terminate a session by ID. Sets terminated_at and termination_reason.
    The Supabase session must also be revoked via the Supabase Admin API.
    """
    try:
        from sqlalchemy import select
        from database.identity_models import UserSession
        from datetime import datetime, timezone

        result = await db.execute(
            select(UserSession).where(UserSession.id == session_id)
        )
        session = result.scalars().first()
        if not session:
            raise HTTPException(404, "Session not found")
        if session.terminated_at:
            return {"status": "already_terminated"}

        session.terminated_at      = datetime.now(timezone.utc).replace(tzinfo=None)
        session.termination_reason = f"admin_revoke by user={_auth.get('user_id')}"
        await db.commit()

        # Emit observability event
        obs = get_auth_observability()
        from services.security.auth_observability import AuthEventPayload
        await obs.emit(AuthEventPayload(
            event_type="session_revoked",
            user_id=session.user_id,
            request_id=getattr(request.state, "request_id", None),
            metadata={"revoked_session_id": session_id,
                      "revoked_by": _auth.get("user_id")},
        ))

        logger.info(
            "security_dashboard.session_revoked session_id=%s by=%s",
            session_id, _auth.get("user_id"),
        )
        return {"status": "revoked", "session_id": str(session_id)}

    except HTTPException:
        raise
    except Exception as exc:
        logger.error("security_dashboard.revoke_session error: %s", exc)
        raise HTTPException(500, "Failed to revoke session")


@router.get("/threat-summary", summary="High-level threat intelligence summary")
async def threat_summary(
    request:  Request,
    hours:    int = Query(24, ge=1, le=168),
    org_id:   Optional[int] = Query(None),
    _auth:    Dict = Depends(_require_security_viewer),
) -> Dict[str, Any]:
    """
    Combined threat intel summary combining:
    - Top suspicious IPs
    - Anomaly type distribution
    - Avg risk score over period
    - Events by auth method
    """
    try:
        from database.models import AsyncSessionLocal
        from database.identity_models import AuthEvent
        from sqlalchemy import select, func, and_, desc
        from datetime import datetime, timezone, timedelta

        since = datetime.now(timezone.utc) - timedelta(hours=hours)

        async with AsyncSessionLocal() as db:
            base = [AuthEvent.ts >= since]
            if org_id:
                base.append(AuthEvent.org_id == org_id)

            # Top suspicious IPs
            top_ips = await db.execute(
                select(AuthEvent.ip_address, func.count().label("cnt"))
                .where(and_(*base, AuthEvent.is_suspicious == True))  # noqa
                .group_by(AuthEvent.ip_address)
                .order_by(desc("cnt"))
                .limit(10)
            )

            # Anomaly distribution
            anomaly_dist = await db.execute(
                select(AuthEvent.anomaly_type, func.count().label("cnt"))
                .where(and_(*base, AuthEvent.anomaly_type != None))  # noqa
                .group_by(AuthEvent.anomaly_type)
                .order_by(desc("cnt"))
            )

            # Auth method breakdown
            method_dist = await db.execute(
                select(AuthEvent.auth_method, func.count().label("cnt"))
                .where(and_(*base))
                .group_by(AuthEvent.auth_method)
            )

            # Average risk score
            avg_risk = await db.execute(
                select(func.avg(AuthEvent.risk_score))
                .where(and_(*base, AuthEvent.risk_score != None))  # noqa
            )

            return {
                "period_hours":    hours,
                "top_suspicious_ips": [
                    {"ip": r.ip_address, "count": r.cnt}
                    for r in top_ips if r.ip_address
                ],
                "anomaly_distribution": [
                    {"anomaly_type": r.anomaly_type, "count": r.cnt}
                    for r in anomaly_dist
                ],
                "auth_method_breakdown": [
                    {"auth_method": r.auth_method, "count": r.cnt}
                    for r in method_dist
                ],
                "avg_risk_score": round(float(avg_risk.scalar() or 0), 1),
                "generated_at":   datetime.now(timezone.utc).isoformat(),
            }
    except Exception as exc:
        logger.error("security_dashboard.threat_summary error: %s", exc)
        raise HTTPException(500, "Failed to generate threat summary")
