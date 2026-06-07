"""
Tenant-Aware RBAC Middleware — Phase 5
========================================
Enriches request.state with org_id and org_role after JWT/API key validation.
Called after ZeroTrustMiddleware attaches request.state.auth.

Provides FastAPI dependencies:
  require_org_role(min_role)  — enforce minimum role in the request's org
  get_org_context()           — return (org_id, role) without hard-fail
  require_workspace_access()  — verify workspace-level permission
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional, Tuple

from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from dependencies import get_db

logger = logging.getLogger(__name__)

# Role hierarchy — higher index = higher privilege
_ROLE_RANK: Dict[str, int] = {
    "readonly":  0,
    "analyst":   1,
    "developer": 2,
    "admin":     3,
    "owner":     4,
}


async def _resolve_org_role(
    request: Request,
    db: AsyncSession,
) -> Tuple[Optional[int], Optional[str]]:
    """
    Resolve (org_id, role_name) for the authenticated user from:
    1. request.state.auth.user_id (attached by ZeroTrustMiddleware)
    2. X-Org-ID header (validated against OrgMembership — never trusted raw)
    3. JWT claims app_metadata.org_id (Supabase custom claims)

    Returns (None, None) if no org context can be determined.
    """
    auth = getattr(request.state, "auth", None)
    if not auth or not auth.user_id:
        return None, None

    # 1. Try org_id from JWT custom claims (populated by Supabase hook)
    org_id: Optional[int] = getattr(request.state, "org_id", None)

    # 2. Try X-Org-ID header (verified against membership, NOT trusted blindly)
    if not org_id:
        header_org = request.headers.get("X-Org-ID")
        if header_org:
            try:
                org_id = int(header_org)
            except (ValueError, TypeError):
                org_id = None

    if not org_id:
        return None, None

    # Resolve local user_id from Supabase UUID sub
    try:
        from services.auth_service import resolve_local_user_id_from_sub
        local_uid = await resolve_local_user_id_from_sub(db, auth.user_id)
        if not local_uid:
            return org_id, None
    except Exception:
        return org_id, None

    # Look up OrgMembership
    try:
        from sqlalchemy import select
        from database.identity_models import OrgMembership

        result = await db.execute(
            select(OrgMembership)
            .where(OrgMembership.org_id == org_id)
            .where(OrgMembership.user_id == local_uid)
            .where(OrgMembership.suspended_at == None)  # noqa: E711
        )
        membership = result.scalars().first()
        if membership:
            # Cache on request.state for downstream use
            request.state.org_id   = org_id
            request.state.org_role = membership.role_name
            return org_id, membership.role_name
    except Exception as exc:
        logger.debug("rbac_middleware._resolve_org_role error: %s", exc)

    return org_id, None


def require_org_role(min_role: str = "readonly"):
    """
    FastAPI dependency factory: require minimum org role.

    Usage:
        @router.get("/org/{org_id}/settings")
        async def get_settings(
            org_id: int,
            _: None = Depends(require_org_role("admin")),
        ):
            ...
    """
    async def _dep(
        request: Request,
        db:      AsyncSession = Depends(get_db),
    ) -> Tuple[int, str]:
        org_id, role = await _resolve_org_role(request, db)
        if not org_id:
            raise HTTPException(403, "Organization context required")
        if not role:
            raise HTTPException(403, f"Not a member of organization {org_id}")

        min_rank  = _ROLE_RANK.get(min_role, 0)
        user_rank = _ROLE_RANK.get(role, -1)
        if user_rank < min_rank:
            raise HTTPException(
                403,
                f"Requires {min_role} role (current: {role})"
            )

        # Emit RBAC allow to observability
        try:
            from services.security.auth_observability import get_auth_observability, AuthEventPayload
            auth = getattr(request.state, "auth", None)
            obs = get_auth_observability()
            # Only log denials in hot path; allows are captured by access logs
        except Exception:
            pass

        return org_id, role

    return _dep


async def get_org_context(
    request: Request,
    db:      AsyncSession = Depends(get_db),
) -> Tuple[Optional[int], Optional[str]]:
    """
    FastAPI dependency: return (org_id, role) without hard-failing.
    Use when org context is optional for the endpoint.
    """
    return await _resolve_org_role(request, db)


def require_workspace_permission(permission: str = "read"):
    """
    FastAPI dependency factory: verify workspace-level permission.

    Usage:
        @router.get("/workspaces/{workspace_id}/memory")
        async def get_memory(
            workspace_id: int,
            _: None = Depends(require_workspace_permission("read")),
        ):
            ...
    """
    async def _dep(
        workspace_id: int,
        request:      Request,
        db:           AsyncSession = Depends(get_db),
    ) -> None:
        auth = getattr(request.state, "auth", None)
        if not auth or not auth.user_id:
            raise HTTPException(401, "Authentication required")

        try:
            from services.auth_service import resolve_local_user_id_from_sub
            local_uid = await resolve_local_user_id_from_sub(db, auth.user_id)
            if not local_uid:
                raise HTTPException(403, "Unable to resolve user")

            # Check explicit workspace permission grant
            from sqlalchemy import select, and_
            from database.identity_models import WorkspacePermission
            from database.models import Workspace

            # Get workspace to find its org
            ws_result = await db.execute(
                select(Workspace).where(Workspace.id == workspace_id)
            )
            ws = ws_result.scalars().first()
            if not ws:
                raise HTTPException(404, f"Workspace {workspace_id} not found")

            # Check explicit grant (user-level overrides)
            explicit = await db.execute(
                select(WorkspacePermission)
                .where(WorkspacePermission.workspace_id == workspace_id)
                .where(WorkspacePermission.user_id == local_uid)
            )
            wp = explicit.scalars().first()

            if wp:
                granted_rank = {"none": -1, "read": 0, "write": 1, "admin": 2}
                req_rank     = {"read": 0, "write": 1, "admin": 2}
                if granted_rank.get(wp.permission, -1) < req_rank.get(permission, 0):
                    raise HTTPException(
                        403,
                        f"Workspace {workspace_id}: requires {permission} permission"
                    )
                return  # Explicit grant satisfied

            # Fall back to org-level role check
            org_id = ws.organization_id
            from database.identity_models import OrgMembership
            m_result = await db.execute(
                select(OrgMembership)
                .where(OrgMembership.org_id == org_id)
                .where(OrgMembership.user_id == local_uid)
                .where(OrgMembership.suspended_at == None)  # noqa
            )
            membership = m_result.scalars().first()
            if not membership:
                raise HTTPException(403, f"Not a member of organization {org_id}")

            # Map org role to workspace permission
            role_to_perm = {
                "owner":     "admin",
                "admin":     "admin",
                "developer": "write",
                "analyst":   "read",
                "readonly":  "read",
            }
            effective_perm = role_to_perm.get(membership.role_name, "none")
            perm_rank  = {"none": -1, "read": 0, "write": 1, "admin": 2}
            if perm_rank.get(effective_perm, -1) < perm_rank.get(permission, 0):
                raise HTTPException(
                    403,
                    f"Workspace {workspace_id}: {membership.role_name} role has {effective_perm} access, requires {permission}"
                )

        except HTTPException:
            raise
        except Exception as exc:
            logger.error("require_workspace_permission error: %s", exc)
            raise HTTPException(500, "Permission check failed")

    return _dep


async def enrich_request_with_org_context(
    request: Request,
    db:      AsyncSession,
) -> None:
    """
    Populate request.state.org_id and request.state.org_role.
    Called from the auth middleware chain or a startup middleware.
    """
    auth = getattr(request.state, "auth", None)
    if not auth:
        return

    # Extract org_id from JWT claims (Supabase custom claims hook)
    # Supabase can inject org_id via a database function hook:
    #   create or replace function auth.custom_access_token_hook(event jsonb)
    #   returns jsonb as $$ ... $$ language plpgsql;
    # The org_id lands in app_metadata.org_id
    org_id, role = await _resolve_org_role(request, db)
    if org_id:
        request.state.org_id   = org_id
        request.state.org_role = role
