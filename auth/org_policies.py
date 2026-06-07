"""
auth/org_policies.py  —  P2-3: Organisation-Level Auth Policy Enforcement
==========================================================================

Defines and enforces per-organisation authentication constraints:

  - Allowed auth methods  (jwt_only | api_key_only | both)
  - Allowed IP ranges     (CIDR allowlist)
  - Required scopes       (minimum set of scopes for all org API keys)
  - SCIM 2.0 stub         (user provisioning endpoint marker)

Usage (FastAPI dependency):
    from auth.org_policies import require_org_policy
    @router.get("/org/{org_id}/data")
    async def org_data(request: Request, _=Depends(require_org_policy)):
        ...

Policies are loaded from the database (OrgAuthPolicy table, if present)
with a fallback to permissive defaults so the system is not blocked by missing
policy rows in staging or early production.
"""
from __future__ import annotations

import ipaddress
import logging
from enum import Enum
from typing import List, Optional

from fastapi import Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession



logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Policy model
# ---------------------------------------------------------------------------

class AllowedAuthMethod(str, Enum):
    JWT_ONLY     = "jwt_only"
    API_KEY_ONLY = "api_key_only"
    BOTH         = "both"


class OrgPolicy(BaseModel):
    org_id:          str
    auth_method:     AllowedAuthMethod = AllowedAuthMethod.BOTH
    ip_allowlist:    List[str] = []          # CIDR strings e.g. ["10.0.0.0/8"]
    required_scopes: List[str] = []          # minimum scopes for all org API keys
    scim_enabled:    bool       = False       # SCIM 2.0 user provisioning stub


# Permissive default used when no policy row exists for an org
_DEFAULT_POLICY = OrgPolicy(org_id="*")


# ---------------------------------------------------------------------------
# Policy store (in-memory cache; replace with DB query when OrgAuthPolicy
# table is introduced via Alembic migration)
# ---------------------------------------------------------------------------

_POLICY_CACHE: dict[str, OrgPolicy] = {}
_REDIS_CLIENT = None

def set_redis_client(client) -> None:
    """Set the Redis client to use for distributed policy caching."""
    global _REDIS_CLIENT
    _REDIS_CLIENT = client

def get_org_policy(org_id: str) -> OrgPolicy:
    """Return the policy for org_id, falling back to the permissive default."""
    if _REDIS_CLIENT:
        try:
            import json
            cached = _REDIS_CLIENT.get(f"org_policy:{org_id}")
            if cached:
                data = json.loads(cached)
                return OrgPolicy(**data)
        except Exception as e:
            logger.warning("Redis policy cache read failed: %s. Falling back to memory.", e)

    return _POLICY_CACHE.get(org_id, _DEFAULT_POLICY)


def set_org_policy(policy: OrgPolicy) -> None:
    """Upsert a policy into the in-memory cache (used by tests and admin API)."""
    _POLICY_CACHE[policy.org_id] = policy
    if _REDIS_CLIENT:
        try:
            _REDIS_CLIENT.set(f"org_policy:{policy.org_id}", policy.model_dump_json())
        except Exception as e:
            logger.warning("Redis policy cache write failed: %s", e)


# ---------------------------------------------------------------------------
# IP allowlist helper
# ---------------------------------------------------------------------------

def _ip_is_allowed(client_ip: str, allowlist: List[str]) -> bool:
    """Return True if allowlist is empty (open) or client_ip is in any CIDR."""
    if not allowlist:
        return True
    try:
        addr = ipaddress.ip_address(client_ip)
        return any(addr in ipaddress.ip_network(cidr, strict=False) for cidr in allowlist)
    except ValueError:
        logger.warning("org_policies.invalid_ip client_ip=%s", client_ip)
        return False


# ---------------------------------------------------------------------------
# Auth-method gate helper
# ---------------------------------------------------------------------------

def _check_auth_method(policy: OrgPolicy, request: Request) -> None:
    """Raise 403 if the request uses an auth method forbidden by the org policy."""
    # SECURITY: Check the validated auth context set by ZeroTrustMiddleware,
    # NOT raw request headers. A raw Bearer header does not mean the token
    # was successfully validated.
    auth_context = getattr(request.state, 'auth_context', None)

    if auth_context is not None:
        # Use the validated auth method from middleware
        auth_method = getattr(auth_context, 'auth_method', None)
        has_jwt = auth_method == 'jwt'
        has_api_key = auth_method == 'api_key'
    else:
        # Fallback: if no auth context set (pre-auth check), inspect headers
        # but mark as potentially unauthenticated
        logger.debug(
            "No auth_context in request.state during org policy check — "
            "middleware may not have run yet. Defaulting to restrictive mode."
        )
        has_jwt = False
        has_api_key = False

    if policy.auth_method == AllowedAuthMethod.JWT_ONLY and not has_jwt:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Organisation '{policy.org_id}' only allows JWT authentication",
        )
    if policy.auth_method == AllowedAuthMethod.API_KEY_ONLY and not has_api_key:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Organisation '{policy.org_id}' only allows API key authentication",
        )


# ---------------------------------------------------------------------------
# FastAPI dependency
# ---------------------------------------------------------------------------

async def require_org_policy(request: Request) -> OrgPolicy:
    """FastAPI dependency: enforce the org's auth policy for the current request.

    Reads org_id from request.state.tenant_id (set by TenantMiddleware).
    Raises 403 on policy violations; returns the matching OrgPolicy on success.
    """
    org_id = getattr(request.state, "tenant_id", None) or "*"
    policy = get_org_policy(org_id)

    # 1. IP allowlist check
    client_ip = request.client.host if request.client else "unknown"
    if not _ip_is_allowed(client_ip, policy.ip_allowlist):
        logger.warning(
            "org_policies.ip_blocked org_id=%s client_ip=%s",
            org_id, client_ip,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Request origin not in organisation IP allowlist",
        )

    # 2. Auth method check
    _check_auth_method(policy, request)

    # 3. Required-scope enforcement is handled by require_scope() dependency
    #    at the route level; here we just surface the policy so routes can
    #    inspect policy.required_scopes if they need to.

    return policy


# ---------------------------------------------------------------------------
# Startup initializer
# ---------------------------------------------------------------------------

async def initialize_org_policies(db_session=None, redis_client=None) -> int:
    """
    Load all org authentication policies from the database at startup.
    Call this in the application lifespan startup hook.

    NOTE: Requires the 'org_auth_policies' table to exist with at minimum these
    columns: org_id, allowed_auth_methods, ip_allowlist, required_scopes,
    jwt_only, active.  Create it via an Alembic migration if it does not exist.

    Returns: Number of policies loaded.
    """
    loaded = 0
    try:
        if db_session is not None:
            from sqlalchemy import text
            result = await db_session.execute(
                text(
                    "SELECT org_id, allowed_auth_methods, ip_allowlist, "
                    "required_scopes, jwt_only "
                    "FROM org_auth_policies WHERE active = true"
                )
            )
            rows = result.fetchall()
            for row in rows:
                # Determine auth_method enum from stored values
                allowed = row.allowed_auth_methods or []
                if row.jwt_only:
                    auth_method = AllowedAuthMethod.JWT_ONLY
                elif isinstance(allowed, list) and "api_key_only" in allowed:
                    auth_method = AllowedAuthMethod.API_KEY_ONLY
                else:
                    auth_method = AllowedAuthMethod.BOTH

                policy = OrgPolicy(
                    org_id=row.org_id,
                    auth_method=auth_method,
                    ip_allowlist=row.ip_allowlist or [],
                    required_scopes=row.required_scopes or [],
                )
                _POLICY_CACHE[row.org_id] = policy
                if redis_client:
                    try:
                        redis_client.set(f"org_policy:{row.org_id}", policy.model_dump_json())
                    except Exception as redis_e:
                        logger.warning("Failed to cache org policy in Redis: %s", redis_e)
                loaded += 1
            logger.info("Loaded %d org auth policies from DB at startup", loaded)
    except Exception as e:
        logger.warning(
            "Could not load org policies from DB at startup: %s. "
            "All orgs will use default permissive policy until policies are set manually.",
            e,
        )
    return loaded


# ---------------------------------------------------------------------------
# SCIM 2.0 stub
# ---------------------------------------------------------------------------

class SCIMUserStub(BaseModel):
    """Minimal SCIM 2.0 User representation (RFC 7643 §4.1)."""
    model_config = {"populate_by_name": True}  # camelCase


def scim_not_implemented() -> None:
    """Placeholder raised by SCIM endpoints until provisioning is implemented."""
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="SCIM 2.0 provisioning is not yet enabled. Contact support.",
    )
