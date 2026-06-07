from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from fastapi import HTTPException, Request
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import Organization, OrganizationMember
from services.auth_service import resolve_local_user_id_from_sub
from services.authz import require_org_membership


@dataclass(frozen=True)
class TenantContext:
    subject: str
    user_id: int
    org_id: int
    role: str


def get_requested_org_id(request: Request | None) -> Optional[int]:
    if request is None:
        return None

    header_value = (
        request.headers.get("X-Org-ID")
        or request.headers.get("X-Tenant-ID")
        or getattr(getattr(request, "state", None), "requested_org_id", None)
    )
    if header_value in (None, ""):
        return None

    try:
        return int(str(header_value).strip())
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Invalid organization id header") from exc


def require_requested_org_id(request: Request | None) -> int:
    org_id = get_requested_org_id(request)
    if org_id is None or int(org_id) <= 0:
        raise HTTPException(status_code=400, detail="X-Org-ID header is required")
    return int(org_id)


async def _get_first_membership(db: AsyncSession, user_id: int) -> Optional[OrganizationMember]:
    result = await db.execute(
        select(OrganizationMember)
        .filter(OrganizationMember.user_id == user_id)
        .order_by(OrganizationMember.organization_id.asc(), OrganizationMember.id.asc())
    )
    return result.scalars().first()


async def _ensure_personal_org(db: AsyncSession, user_id: int) -> OrganizationMember:
    membership = await _get_first_membership(db, user_id)
    if membership:
        return membership

    org = Organization(name=f"Personal Workspace {user_id}", owner_user_id=user_id, org_id=None)
    db.add(org)
    await db.flush()
    org.org_id = org.id

    membership = OrganizationMember(
        organization_id=org.id,
        user_id=user_id,
        role="owner",
        org_id=org.id,
    )
    db.add(membership)
    # Use flush() not commit() — let the caller control the transaction boundary.
    # commit() here would prematurely close the session's transaction, potentially
    # orphaning the org record if the outer resolve_tenant_context later fails.
    await db.flush()
    return membership


async def resolve_tenant_context(
    db: AsyncSession,
    *,
    subject: Optional[str] = None,
    user_id: Optional[int] = None,
    requested_org_id: Optional[int] = None,
) -> TenantContext:
    if user_id is None:
        if not subject:
            raise HTTPException(status_code=401, detail="Authentication required")
        user_id = await resolve_local_user_id_from_sub(db, subject)
        if user_id is None:
            raise HTTPException(status_code=500, detail="Unable to provision authenticated user")
    if not subject:
        subject = f"user:{user_id}"

    membership = await _ensure_personal_org(db, user_id)
    org_id = requested_org_id or membership.organization_id
    membership = await require_org_membership(
        db,
        user_id,
        org_id,
        minimum_role="member",
        error_message="You do not belong to this organization.",
    )
    return TenantContext(
        subject=str(subject),
        user_id=user_id,
        org_id=int(membership.organization_id),
        role=str(membership.role or "member"),
    )


async def bind_db_tenant_context(db: AsyncSession, tenant: TenantContext) -> None:
    db.sync_session.info["current_org_id"] = tenant.org_id
    db.sync_session.info["current_user_id"] = tenant.user_id
    db.sync_session.info["current_subject"] = tenant.subject

    bind = db.get_bind()
    if bind is None or bind.dialect.name != "postgresql":
        return

    await db.execute(
        text("select set_config('app.current_org_id', :org_id, true)"),
        {"org_id": str(tenant.org_id)},
    )
    await db.execute(
        text("select set_config('app.current_user_id', :user_id, true)"),
        {"user_id": str(tenant.user_id)},
    )
