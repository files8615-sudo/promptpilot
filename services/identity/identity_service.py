"""
Identity Service — Unified Cross-Platform Identity Layer

Manages one account across:
  - VS Code Extension
  - Web App
  - Browser Extension
  - Mobile-ready APIs

Design:
  - One user row, many sessions (device-scoped)
  - Org membership with RBAC roles (owner/admin/member/viewer)
  - Tenant-isolated: every query scoped by org_id
  - Wallet is owned by user, shared across all devices
  - Session tokens are short-lived JWTs, refresh tokens are opaque

Key invariants:
  - A user always has at most ONE active org membership per org
  - Sessions are device-bound; revocation is per-session or all-sessions
  - Wallet version is monotonically increasing (optimistic concurrency)
"""
from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from typing import Optional

from sqlalchemy import select, update, and_, func
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


# ── Role constants ─────────────────────────────────────────────────────────
ROLE_OWNER   = "owner"
ROLE_ADMIN   = "admin"
ROLE_MEMBER  = "member"
ROLE_VIEWER  = "viewer"

ROLE_PERMISSIONS: dict[str, set[str]] = {
    ROLE_OWNER:  {"read", "write", "billing", "admin", "delete_org"},
    ROLE_ADMIN:  {"read", "write", "billing", "admin"},
    ROLE_MEMBER: {"read", "write"},
    ROLE_VIEWER: {"read"},
}


# ── Dataclasses ────────────────────────────────────────────────────────────

@dataclass
class UserIdentity:
    user_id: int
    email: str
    display_name: str
    plan_code: str
    org_id: Optional[int]
    org_role: Optional[str]
    is_active: bool
    created_at: datetime


@dataclass
class OrgContext:
    org_id: int
    org_name: str
    billing_email: str
    subscription_plan: str
    seat_count: int
    role: str                           # caller's role in this org
    permissions: set[str]


@dataclass
class MembershipResult:
    success: bool
    user_id: int
    org_id: int
    role: str
    error: Optional[str] = None


# ── Identity Service ───────────────────────────────────────────────────────

class IdentityService:
    """
    Unified identity service. All methods are async-safe and tenant-isolated.
    """

    async def get_user(
        self, db: AsyncSession, user_id: int,
    ) -> Optional[UserIdentity]:
        """Fetch user identity with current plan and org context."""
        from database.models import User, Subscription, Plan, OrganizationMember

        result = await db.execute(
            select(User).where(User.id == user_id, User.is_active == True)
        )
        user = result.scalar_one_or_none()
        if not user:
            return None

        # Get active subscription
        sub_result = await db.execute(
            select(Subscription, Plan)
            .join(Plan, Plan.id == Subscription.plan_id)
            .where(
                Subscription.user_id == user_id,
                Subscription.active == True,
            )
            .limit(1)
        )
        sub_row = sub_result.first()
        plan_code = sub_row.Plan.code if sub_row else "free"

        # Get primary org membership
        mem_result = await db.execute(
            select(OrganizationMember)
            .where(OrganizationMember.user_id == user_id)
            .order_by(OrganizationMember.created_at.asc())
            .limit(1)
        )
        mem = mem_result.scalar_one_or_none()

        return UserIdentity(
            user_id=user.id,
            email=user.email,
            display_name=getattr(user, "display_name", user.email),
            plan_code=plan_code,
            org_id=mem.organization_id if mem else None,
            org_role=mem.role if mem else None,
            is_active=user.is_active,
            created_at=user.created_at,
        )

    async def get_org_context(
        self, db: AsyncSession, user_id: int, org_id: int,
    ) -> Optional[OrgContext]:
        """Get org context from caller's perspective (role-scoped)."""
        from database.models import Organization, OrganizationMember, Subscription, Plan

        # Verify membership
        mem_result = await db.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == org_id,
                OrganizationMember.user_id == user_id,
            )
        )
        mem = mem_result.scalar_one_or_none()
        if not mem:
            return None

        org_result = await db.execute(
            select(Organization).where(Organization.id == org_id)
        )
        org = org_result.scalar_one_or_none()
        if not org:
            return None

        # Get org subscription
        sub_result = await db.execute(
            select(Subscription, Plan)
            .join(Plan, Plan.id == Subscription.plan_id)
            .where(
                Subscription.organization_id == org_id,
                Subscription.active == True,
            )
            .limit(1)
        )
        sub_row = sub_result.first()
        plan_code = sub_row.Plan.code if sub_row else "free"

        # Count seats
        seat_count_result = await db.execute(
            select(func.count(OrganizationMember.id)).where(
                OrganizationMember.organization_id == org_id
            )
        )
        seat_count = seat_count_result.scalar() or 0

        role = mem.role
        permissions = ROLE_PERMISSIONS.get(role, set())

        return OrgContext(
            org_id=org.id,
            org_name=org.name,
            billing_email=getattr(org, "billing_email", ""),
            subscription_plan=plan_code,
            seat_count=seat_count,
            role=role,
            permissions=permissions,
        )

    async def add_member(
        self,
        db: AsyncSession,
        org_id: int,
        inviter_user_id: int,
        invitee_user_id: int,
        role: str = ROLE_MEMBER,
    ) -> MembershipResult:
        """Add a user to an org. Inviter must have admin permissions."""
        from database.models import OrganizationMember

        # Verify inviter has admin
        ctx = await self.get_org_context(db, inviter_user_id, org_id)
        if not ctx or "admin" not in ctx.permissions:
            return MembershipResult(
                success=False, user_id=invitee_user_id, org_id=org_id,
                role=role, error="Insufficient permissions",
            )

        # Check not already a member
        existing = await db.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == org_id,
                OrganizationMember.user_id == invitee_user_id,
            )
        )
        if existing.scalar_one_or_none():
            return MembershipResult(
                success=False, user_id=invitee_user_id, org_id=org_id,
                role=role, error="Already a member",
            )

        if role not in ROLE_PERMISSIONS:
            return MembershipResult(
                success=False, user_id=invitee_user_id, org_id=org_id,
                role=role, error=f"Unknown role: {role}",
            )

        member = OrganizationMember(
            organization_id=org_id,
            user_id=invitee_user_id,
            role=role,
        )
        db.add(member)
        await db.flush()

        logger.info(
            "Member added: org=%d user=%d role=%s by=%d",
            org_id, invitee_user_id, role, inviter_user_id,
        )
        return MembershipResult(success=True, user_id=invitee_user_id, org_id=org_id, role=role)

    async def remove_member(
        self, db: AsyncSession, org_id: int, remover_user_id: int, target_user_id: int,
    ) -> bool:
        """Remove a member from org. Cannot remove the last owner."""
        from database.models import OrganizationMember

        ctx = await self.get_org_context(db, remover_user_id, org_id)
        if not ctx or "admin" not in ctx.permissions:
            return False

        # Prevent removing last owner
        if target_user_id == remover_user_id:
            owner_count_result = await db.execute(
                select(func.count(OrganizationMember.id)).where(
                    OrganizationMember.organization_id == org_id,
                    OrganizationMember.role == ROLE_OWNER,
                )
            )
            if (owner_count_result.scalar() or 0) <= 1:
                logger.warning("Cannot remove last owner from org=%d", org_id)
                return False

        await db.execute(
            OrganizationMember.__table__.delete().where(
                and_(
                    OrganizationMember.organization_id == org_id,
                    OrganizationMember.user_id == target_user_id,
                )
            )
        )
        await db.flush()
        return True

    async def check_permission(
        self,
        db: AsyncSession,
        user_id: int,
        org_id: int,
        permission: str,
    ) -> bool:
        """Quick permission check for API authorization."""
        ctx = await self.get_org_context(db, user_id, org_id)
        return ctx is not None and permission in ctx.permissions

    @staticmethod
    def compute_tenant_key(org_id: Optional[int], user_id: int) -> str:
        """Stable tenant isolation key for cache namespacing."""
        if org_id:
            return f"org:{org_id}"
        return f"user:{user_id}"


_service: Optional[IdentityService] = None


def get_identity_service() -> IdentityService:
    global _service
    if _service is None:
        _service = IdentityService()
    return _service
