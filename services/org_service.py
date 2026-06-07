"""
Organization & RBAC Service -- Step 4

Provides org-level tenancy and role-based access control for enterprise deployment.

Roles:
  - admin:   full access, manage team members, view all org traces
  - member:  standard access, view own traces + org-level aggregates
  - viewer:  read-only access, no mutation
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

logger = logging.getLogger(__name__)


class OrgRole(str, Enum):
    ADMIN = "admin"
    MEMBER = "member"
    VIEWER = "viewer"


@dataclass
class OrgMembership:
    org_id: str
    user_id: str
    role: OrgRole = OrgRole.MEMBER


@dataclass
class Organization:
    org_id: str
    name: str
    plan: str = "pilot"
    members: list[OrgMembership] = field(default_factory=list)
    settings: dict[str, Any] = field(default_factory=dict)


# ── In-memory registry (swap for DB in production) ──────────────────────────

_org_registry: dict[str, Organization] = {}
_user_to_org: dict[str, OrgMembership] = {}


def register_org(org_id: str, name: str, plan: str = "pilot") -> Organization:
    org = Organization(org_id=org_id, name=name, plan=plan)
    _org_registry[org_id] = org
    return org


def add_member(org_id: str, user_id: str, role: OrgRole = OrgRole.MEMBER) -> OrgMembership:
    if org_id not in _org_registry:
        raise ValueError(f"Organization {org_id} not found")
    membership = OrgMembership(org_id=org_id, user_id=user_id, role=role)
    _org_registry[org_id].members.append(membership)
    _user_to_org[user_id] = membership
    return membership


def get_user_org(user_id: str) -> Optional[OrgMembership]:
    """Return the org membership for a user, or None if unaffiliated."""
    return _user_to_org.get(user_id)


def get_org(org_id: str) -> Optional[Organization]:
    return _org_registry.get(org_id)


def require_role(user_id: str, minimum_role: OrgRole) -> OrgMembership:
    """
    Assert that a user has at least the specified role.
    Raises PermissionError if not.
    """
    membership = get_user_org(user_id)
    if not membership:
        raise PermissionError(f"User {user_id} is not a member of any organization")

    role_hierarchy = {OrgRole.VIEWER: 0, OrgRole.MEMBER: 1, OrgRole.ADMIN: 2}
    if role_hierarchy.get(membership.role, 0) < role_hierarchy.get(minimum_role, 0):
        raise PermissionError(
            f"User {user_id} has role '{membership.role}' but '{minimum_role}' is required"
        )
    return membership


def get_org_member_ids(org_id: str) -> list[str]:
    """Return all user_ids in an organization."""
    org = _org_registry.get(org_id)
    if not org:
        return []
    return [m.user_id for m in org.members]


def resolve_trace_scope(user_id: str) -> dict[str, Any]:
    """
    Return the trace visibility scope for a user.

    Admin/Member: can see all org traces.
    Viewer: can see aggregated org stats only.
    Unaffiliated: user-level scope only.
    """
    membership = get_user_org(user_id)
    if not membership:
        return {"scope": "user", "user_id": user_id, "org_id": None}

    if membership.role in (OrgRole.ADMIN, OrgRole.MEMBER):
        return {
            "scope": "org",
            "user_id": user_id,
            "org_id": membership.org_id,
            "visible_user_ids": get_org_member_ids(membership.org_id),
        }
    return {
        "scope": "org_readonly",
        "user_id": user_id,
        "org_id": membership.org_id,
        "visible_user_ids": [user_id],
    }
