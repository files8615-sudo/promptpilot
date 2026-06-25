"""
Authentication Service -- Step 18
Leverages Supabase Auth for SSO, Google login, email/password, and magic links.
Replaces the need for external identity providers like WorkOS by natively using
the already integrated Supabase ecosystem for 90% of early users.
"""
import hashlib
import secrets
import time
from datetime import datetime, timezone

from fastapi import HTTPException, status, Depends, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError
from typing import Optional
from database.service import DatabaseService
from auth import verify_token
from dependencies import get_db
import logging

logger = logging.getLogger(__name__)

security = HTTPBearer(auto_error=False)


def _utcnow() -> datetime:
    """Return current UTC time as timezone-naive datetime for DB storage.
    Replaces the deprecated datetime.utcnow() (deprecated in Python 3.12,
    removed in Python 3.14).
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _sha256_key(raw_key: str) -> str:
    """Return hex SHA-256 digest of a raw API key."""
    return hashlib.sha256(raw_key.encode()).hexdigest()


def _extract_key_prefix(raw_key: str) -> str:
    """Extract the 8-char prefix after 'sk-opt-' for indexed DB lookup."""
    # Format: sk-opt-{prefix}.{secret}
    # Fallback: use first 12 chars of the full key
    if raw_key.startswith("sk-opt-") and "." in raw_key:
        prefix_part = raw_key[len("sk-opt-"):]
        return prefix_part.split(".")[0][:12]
    return raw_key[:12]


async def _resolve_api_key_to_auth_context(
    raw_key: str,
    request_id: str,
    spiffe_id: Optional[str] = None,
) -> Optional[object]:
    """
    Resolve an API key to an AuthContext for ZeroTrustMiddleware.
    Uses the new ApiKey table (prefix-indexed + SHA-256) with fallback
    to the legacy users.api_key column during the migration window.
    Returns AuthContext on success, None on failure.
    """
    from middleware.zero_trust_auth import AuthContext
    from sqlalchemy import select
    from database.models import AsyncSessionLocal, ApiKey, User

    key_hash   = _sha256_key(raw_key)
    key_prefix = _extract_key_prefix(raw_key)

    try:
        async with AsyncSessionLocal() as db:
            # ── New ApiKey table (production path) ─────────────────────
            stmt = (
                select(ApiKey)
                .where(ApiKey.key_prefix == key_prefix)
                .where(ApiKey.key_hash_sha256 == key_hash)
                .where(ApiKey.revoked_at == None)   # noqa: E711
            )
            res  = await db.execute(stmt)
            key  = res.scalars().first()

            if key is not None:
                # Update last_used_at using non-deprecated UTC helper
                key.last_used_at = _utcnow()
                await db.commit()
                return AuthContext(
                    user_id=str(key.user_id),
                    service_id=None,
                    plan_code="api_key",
                    jti=f"apikey-{key_prefix}-{request_id}",
                    issued_at=time.time(),
                    expires_at=time.time() + 3600,
                    spiffe_id=spiffe_id,
                    is_service_call=False,
                    request_id=request_id,
                    # F-06: Populate actual scopes from the ApiKey row.
                    # Downstream can call require_scope() or inspect ctx.scopes directly.
                    scopes=list(key.scopes or []),
                )

            # ── Fallback: legacy users.api_key_hash (hash-only lookup) ──────
            # NOTE: Plaintext api_key fallback has been permanently removed (F-02).
            # The migration window is closed. Only SHA-256 hash comparison is allowed.
            stmt2 = select(User).where(User.api_key_hash == key_hash)
            res2  = await db.execute(stmt2)
            user  = res2.scalars().first()

            if user is None:
                return None

            # P2-3 FIX: Use user.id (integer) not user.username (UUID string).
            # Downstream plan enforcement does int(user_id) — passing username caused ValueError.
            return AuthContext(
                user_id=str(user.id),
                service_id=None,
                plan_code="api_key",
                jti=f"apikey-{key_prefix}-{request_id}",
                issued_at=time.time(),
                expires_at=time.time() + 3600,
                spiffe_id=spiffe_id,
                is_service_call=False,
                request_id=request_id,
            )
    except Exception as exc:
        logger.error("API key resolution error: %s", exc)
        return None


# ── P1-1: API Key Scopes ────────────────────────────────────────────────────
#
# Available scopes:
#   inference:read      – Completions and inference endpoints
#   optimization:write  – /api/v1/optimize and variants
#   admin:*             – Admin APIs (isolated, high-trust)
#   billing:read        – Usage and billing visibility
#   workspace:*         – Workspace memory operations
#   insights:read       – Runtime dashboards and metrics
#
VALID_SCOPES = {
    "inference:read",
    "optimization:write",
    "admin:*",
    "billing:read",
    "workspace:*",
    "insights:read",
}

DEFAULT_SCOPES = ["inference:read", "optimization:write"]


def generate_api_key(prefix_len: int = 12) -> tuple[str, str, str]:
    """
    Generate a new API key.
    Returns: (full_key, prefix, secret)
    full_key format: sk-opt-{prefix}.{secret}
    """
    prefix = secrets.token_urlsafe(prefix_len)[:prefix_len]
    secret = secrets.token_urlsafe(32)
    full_key = f"sk-opt-{prefix}.{secret}"
    return full_key, prefix, secret


async def create_api_key(
    db: AsyncSession,
    user_id: int,
    name: Optional[str] = None,
    scopes: Optional[list] = None,
    created_by_ip: Optional[str] = None,
    user_agent_hint: Optional[str] = None,
) -> tuple[str, str, object]:
    """
    Create and persist a new API key.
    Returns (full_key, prefix, ApiKey_row).
    IMPORTANT: full_key is returned exactly once — never stored, never retrievable again.
    """
    from database.models import ApiKey

    full_key, prefix, _ = generate_api_key()
    key_hash = _sha256_key(full_key)
    validated_scopes = [s for s in (scopes or DEFAULT_SCOPES) if s in VALID_SCOPES]

    key_row = ApiKey(
        user_id=user_id,
        key_prefix=prefix,
        key_hash_sha256=key_hash,
        name=name or f"API Key {prefix}",
        scopes=validated_scopes,
        created_by_ip=created_by_ip,
        user_agent_hint=user_agent_hint,
    )
    db.add(key_row)
    await db.commit()
    await db.refresh(key_row)

    logger.info("api_key.created user_id=%s prefix=%s scopes=%s", user_id, prefix, validated_scopes)
    return full_key, prefix, key_row


async def authenticate_api_key(
    db: AsyncSession,
    raw_key: str,
    required_scope: Optional[str] = None,
) -> Optional[object]:
    """
    Authenticate an API key against the ApiKey table.
    Steps:
      1. Extract prefix → fast indexed scan
      2. SHA-256 compare
      3. Check revoked_at IS NULL
      4. Optional scope check
      5. Update last_used_at
    Returns: ApiKey row on success, None on failure.
    """
    from sqlalchemy import select
    from database.models import ApiKey

    key_prefix = _extract_key_prefix(raw_key)
    key_hash   = _sha256_key(raw_key)

    stmt = (
        select(ApiKey)
        .where(ApiKey.key_prefix == key_prefix)
        .where(ApiKey.key_hash_sha256 == key_hash)
        .where(ApiKey.revoked_at == None)   # noqa: E711
    )
    res = await db.execute(stmt)
    key = res.scalars().first()

    if key is None:
        return None

    if required_scope and required_scope not in (key.scopes or []):
        logger.warning(
            "api_key.scope_denied prefix=%s required=%s granted=%s",
            key_prefix, required_scope, key.scopes,
        )
        return None

    # Update last_used_at (best-effort)
    try:
        key.last_used_at = _utcnow()
        await db.commit()
    except Exception:
        pass

    return key


def require_scope(scope: str):
    """
    FastAPI dependency factory: verify the authenticated API key has the required scope.
    Usage:
        @router.get("/protected", dependencies=[Depends(require_scope("inference:read"))])
    """
    from fastapi import Depends
    from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

    _security = HTTPBearer(auto_error=False)

    async def _dep(
        request: Request,
        credentials: Optional[HTTPAuthorizationCredentials] = Depends(_security),
        db: AsyncSession = Depends(get_db),
    ) -> object:
        raw_key = (
            request.headers.get("x-api-key")
            or (credentials.credentials if credentials else None)
        )
        if not raw_key or not raw_key.startswith("sk-opt-"):
            raise HTTPException(
                status_code=401,
                detail="API key required for this endpoint",
                headers={"WWW-Authenticate": "Bearer"},
            )
        key = await authenticate_api_key(db, raw_key, required_scope=scope)
        if key is None:
            raise HTTPException(
                status_code=403,
                detail=f"Missing required scope: {scope}",
            )
        return key

    return _dep



async def get_current_user_optional(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
    db: AsyncSession = Depends(get_db),
) -> Optional[str]:
    # If middleware injected an AuthContext, prefer that (test-friendly bypass).
    try:
        if request is not None and getattr(request.state, "auth", None):
            auth_ctx = request.state.auth
            if getattr(auth_ctx, "user_id", None):
                return auth_ctx.user_id
    except Exception:
        pass

    if not credentials:
        x_api_key = request.headers.get("x-api-key")
        if x_api_key:
            credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=x_api_key)
        else:
            return None

    if credentials.credentials.startswith("sk-opt-"):
        from sqlalchemy import select
        from database.models import User
        key_hash = _sha256_key(credentials.credentials)
        stmt = select(User).where(User.api_key_hash == key_hash)
        res = await db.execute(stmt)
        user = res.scalars().first()
        if user is None:
            # Plaintext fallback removed (F-02). Hash-only lookup.
            return None
        return user.username

    payload = await verify_token(credentials.credentials)
    if payload is None:
        return None

    username: str = payload.get("sub")
    return username

async def get_current_user_required(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: AsyncSession = Depends(get_db),
) -> str:
    # Prefer middleware-injected AuthContext when available (deterministic in tests).
    try:
        if request is not None and getattr(request.state, "auth", None):
            auth_ctx = request.state.auth
            if getattr(auth_ctx, "user_id", None):
                return auth_ctx.user_id

    except Exception:
        pass

    if not credentials:
        x_api_key = request.headers.get("x-api-key")
        if x_api_key:
            credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=x_api_key)
        else:
            logger.warning("auth.missing_credentials path=%s", request.url.path)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required",
                headers={"WWW-Authenticate": "Bearer"},
            )

    if credentials.credentials.startswith("sk-opt-"):
        from sqlalchemy import select
        from database.models import User
        key_hash = _sha256_key(credentials.credentials)
        stmt = select(User).where(User.api_key_hash == key_hash)
        res = await db.execute(stmt)
        user = res.scalars().first()
        if user is None:
            # Plaintext fallback removed (F-02). Hash-only lookup.
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid API key",
                headers={"WWW-Authenticate": "Bearer"},
            )
        # P2-1 FIX: Return the authenticated username immediately.
        # Previously missing — fell through to JWT path, causing 401 for all API key users.
        return user.username

    payload = await verify_token(credentials.credentials)
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    username: str = payload.get("sub")
    if username is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return username


async def require_admin_role(credentials: HTTPAuthorizationCredentials = Depends(security), db: AsyncSession = Depends(get_db)) -> str:
    if not credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
        
    payload = await verify_token(credentials.credentials)
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )
        
    # Use canonical role extraction — checks app_metadata.role (Supabase hook)
    # and falls back to top-level "role" claim. Both locations checked consistently.
    role = _extract_role_from_payload(payload)
    if role not in ("admin", "org_owner"):

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions. Requires admin or org_owner role.",
        )
        
    username: str = payload.get("sub")
    
    from auth import extract_tenant_from_payload
    org_id_str = extract_tenant_from_payload(payload)
    if org_id_str and role != "admin":
        user_id = await resolve_local_user_id_from_sub(db, username)
        if user_id:
            try:
                from services.authz import require_org_membership
                await require_org_membership(db, user_id, int(org_id_str))
            except HTTPException:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User does not belong to the organization.")

    return username


def _extract_role_from_payload(payload: dict) -> str:
    """
    Canonical role extraction from a decoded Supabase JWT payload.

    Supabase puts role information in two possible locations depending on
    whether a custom_access_token_hook is configured:
      1. app_metadata.role  — set by the DB hook (preferred)
      2. Top-level "role"   — set in some custom JWT implementations

    Returns the role string or "" if not found.
    """
    return (
        (payload.get("app_metadata") or {}).get("role")
        or payload.get("role")
        or ""
    )

async def resolve_local_user_id_from_sub(db: AsyncSession, supabase_sub: str) -> Optional[int]:
    """
    Map Supabase JWT `sub` (UUID string) or `guest::ip::{ip}` string to local users.id,
    provisioning a stub row if needed.

    SECURITY (F-14): Format validation gates only the AUTO-PROVISIONING path.
    Existing users with any username are still resolved normally. Only UUID v4
    subs, the `guest::ip::` prefix, and the loadtest dev-user sentinel are
    allowed to trigger creation of new rows — preventing DB flooding via crafted
    JWT `sub` claims.
    """
    import re as _re

    _UUID_RE = _re.compile(
        r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$",
        _re.IGNORECASE,
    )
    _GUEST_RE = _re.compile(r"^guest::ip::[a-zA-Z0-9.\-:_]{1,45}$")
    _DEV_USER_RE = _re.compile(r"^dev-user-id-[0-9a-f\-]{1,40}$", _re.IGNORECASE)

    def _is_provisionable(sub: str) -> bool:
        return bool(
            _UUID_RE.match(sub) or _GUEST_RE.match(sub) or _DEV_USER_RE.match(sub)
        )

    db_service = DatabaseService(db)
    # Always try lookup first — existing rows with any username format are valid.
    user = await db_service.get_current_user_by_username(supabase_sub) if hasattr(db_service, 'get_current_user_by_username') else await db_service.get_user_by_username(supabase_sub)

    if not user:
        # Guard provisioning: only allow recognised sub formats to create new rows.
        # This prevents table-flooding via crafted JWT subs without breaking
        # backward compat for existing seeded/test users.
        if not _is_provisionable(supabase_sub):
            logger.warning(
                "resolve_local_user_id_from_sub: rejected provisioning for unexpected sub format "
                "(len=%d prefix=%.20r)",
                len(supabase_sub),
                supabase_sub,
            )
            return None

        # Sanitize guest username for email if needed
        safe_sub = supabase_sub.replace(":", "_").replace(" ", "_")
        placeholder_email = f"{safe_sub}@placeholder.com"

        user = await db_service.get_user_by_email(placeholder_email)
        if not user:
            try:
                user = await db_service.create_user(
                    username=supabase_sub,
                    email=placeholder_email,
                    password=secrets.token_urlsafe(32)
                )
                logger.info("Provisioned new user record for subject: %s", supabase_sub)
            except IntegrityError:
                await db.rollback()
                user = await db_service.get_user_by_username(supabase_sub) or await db_service.get_user_by_email(placeholder_email)

    if not user:
        logger.error("Unable to provision user record for subject: %s", supabase_sub)
        return None
    return user.id


async def get_current_user_id(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: AsyncSession = Depends(get_db),
) -> int:
    supabase_uuid = await get_current_user_required(request, credentials, db)
    user_id = await resolve_local_user_id_from_sub(db, supabase_uuid)
    if user_id is None:
        raise HTTPException(status_code=500, detail="Unable to provision authenticated user")
    return user_id
