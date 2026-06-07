import os
from database.models import AsyncSessionLocal, AsyncReadSessionLocal
from sqlalchemy.ext.asyncio import AsyncSession
from typing import AsyncGenerator
from fastapi import Request, Depends, HTTPException
from sqlalchemy import text
from typing import Dict, Any

async def get_redis():
    from shared_state import get_cache_redis_client
    redis = get_cache_redis_client()
    if not redis:
        raise HTTPException(status_code=503, detail="Redis cache unavailable")
    yield redis

async def get_current_user_payload(request: Request) -> Dict[str, Any]:
    from auth import verify_token
    auth_header = request.headers.get("Authorization")
    if not auth_header or not auth_header.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header")
    token = auth_header.split(" ", 1)[1]
    payload = await verify_token(token)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid token")
    return payload

async def get_current_user_id(payload: Dict[str, Any] = Depends(get_current_user_payload)) -> int:
    try:
        return int(payload.get("sub", ""))
    except ValueError:
        raise HTTPException(status_code=401, detail="Invalid subject ID in token")

def require_plan(plan_code: str):
    """
    ISSUE-16: API Layer Plan Entitlement Enforcement.
    Enforces server-side subscription state instead of trusting local extension state.
    """
    async def plan_checker(
        user_id: int = Depends(get_current_user_id),
        db: AsyncSession = Depends(get_db)
    ):
        from governance_service import GovernanceService
        gov = GovernanceService(db)
        sub = await gov.get_or_create_subscription(user_id)
        # In a real app, this might check a hierarchy of plans (e.g. "pro" satisfies "basic").
        # Here we just check exact match or active status.
        if not sub or not sub.active or sub.plan_code != plan_code:
            raise HTTPException(status_code=403, detail=f"Feature requires active {plan_code} plan")
        return sub
    return plan_checker

async def require_admin(payload: Dict[str, Any] = Depends(get_current_user_payload)) -> Dict[str, Any]:
    """
    Require the caller to have the 'admin' or 'org_owner' role.

    Uses the canonical role extraction from _extract_role_from_payload():
      1. app_metadata.role  (Supabase custom_access_token_hook)
      2. top-level 'role'   (custom JWT claim)

    The original implementation checked payload.get('roles', []) which is
    NOT populated by Supabase by default and always returned an empty list.
    """
    from services.auth_service import _extract_role_from_payload
    role = _extract_role_from_payload(payload)
    if role not in ("admin", "org_owner"):
        raise HTTPException(status_code=403, detail="Admin access required")
    return payload

def require_role(min_role: str):
    """Require a minimum role using the canonical Supabase role extraction."""
    async def role_checker(payload: Dict[str, Any] = Depends(get_current_user_payload)) -> Dict[str, Any]:
        from services.auth_service import _extract_role_from_payload
        role = _extract_role_from_payload(payload)
        # 'admin' is treated as a superset of all roles
        if role not in (min_role, "admin", "org_owner"):
            raise HTTPException(status_code=403, detail=f"Requires {min_role} role")
        return payload
    return role_checker

async def require_mfa(payload: Dict[str, Any] = Depends(get_current_user_payload)) -> Dict[str, Any]:
    """
    Require multi-factor authentication.

    Checks the Supabase AMR (Authentication Method Reference) array which
    Supabase populates in the JWT after successful TOTP or WebAuthn verification:
        payload["amr"] = [{"method": "totp", "timestamp": ...}]

    The original check (payload.get("mfa_verified")) was wrong — Supabase does
    NOT set that claim. It always returned falsy, making MFA either permanently
    broken (always denying valid MFA users) or permanently bypassed depending
    on where the dependency was applied.

    Frontend must call supabase.auth.mfa.challengeAndVerify() then
    supabase.auth.refreshSession() to obtain a token with AMR entries.
    """
    amr: list = payload.get("amr") or []
    mfa_methods = {entry.get("method") for entry in amr if isinstance(entry, dict)}
    # Supabase populates "totp" for authenticator apps, "webauthn" for passkeys
    if not mfa_methods.intersection({"totp", "webauthn"}):
        raise HTTPException(
            status_code=401,
            detail="MFA verification required for this action",
            headers={"X-MFA-Required": "true"},
        )
    return payload


async def get_db(request: Request) -> AsyncGenerator[AsyncSession, None]:
    """Primary read-write DB session. Sets tenant context for RLS and scoping.

    The tenant id is taken from `request.state.tenant_id` and stored in
    `session.info['current_tenant_id']` for use by the ORM scoping events.
    Additionally, we set a Postgres session-local setting `app.current_tenant`
    so row-level security (RLS) policies can reference it.
    """
    tenant_id = getattr(request.state, "tenant_id", None)
    # Only trust org_id from authenticated state, NEVER from raw headers
    org_id = getattr(request.state, "org_id", None) or getattr(request.state, "requested_org_id", None)
    async with AsyncSessionLocal() as session:
        try:
            if org_id:
                try:
                    org_id_int = int(org_id)
                except (TypeError, ValueError):
                    org_id_int = None
                if org_id_int is not None:
                    session.info["current_org_id"] = org_id_int
                    try:
                        await session.execute(text("SET LOCAL app.current_org_id = :oid"), {"oid": str(org_id_int)})
                    except Exception:
                        pass
            if tenant_id:
                session.info["current_tenant_id"] = tenant_id
                # Set session-local variable so RLS policies can use current_setting('app.current_tenant')
                try:
                    await session.execute(text("SET LOCAL app.current_tenant = :tid"), {"tid": str(tenant_id)})
                except Exception:
                    # Not fatal if the DB doesn't support the var; RLS will be configured accordingly.
                    pass
            yield session
        finally:
            await session.close()


async def get_read_db() -> AsyncGenerator[AsyncSession, None]:
    """Read-only DB session routed to the replica (or primary fallback)."""
    async with AsyncReadSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()
