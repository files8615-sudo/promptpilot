from __future__ import annotations

from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import OrganizationMember

_ROLE_ORDER = {
    "viewer": 0,
    "member": 1,
    "admin": 2,
    "owner": 3,
}


def role_allows(role: str, minimum_role: str) -> bool:
    return _ROLE_ORDER.get((role or "").strip().lower(), -1) >= _ROLE_ORDER.get(minimum_role, 0)


async def get_org_membership(
    db: AsyncSession,
    user_id: int,
    organization_id: Optional[int] = None,
) -> Optional[OrganizationMember]:
    query = select(OrganizationMember).filter(OrganizationMember.user_id == user_id)
    if organization_id is not None:
        query = query.filter(OrganizationMember.organization_id == organization_id)
    query = query.order_by(OrganizationMember.id.asc())
    result = await db.execute(query)
    return result.scalars().first()


async def require_org_membership(
    db: AsyncSession,
    user_id: int,
    organization_id: Optional[int],
    minimum_role: str = "member",
    error_message: Optional[str] = None,
) -> OrganizationMember:
    membership = await get_org_membership(db, user_id, organization_id)
    if not membership:
        raise HTTPException(
            status_code=403,
            detail=error_message or "You do not belong to this organization.",
        )
    if not role_allows(membership.role, minimum_role):
        raise HTTPException(
            status_code=403,
            detail=f"{minimum_role.capitalize()} role required for this organization.",
        )
    return membership
