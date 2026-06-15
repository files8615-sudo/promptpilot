"""
routers/key_management.py  —  P2-2: API Key Lifecycle Management
=================================================================

Endpoints:
  POST   /keys              — create a new API key (returns full key ONCE)
  GET    /keys              — list active keys (prefixes only, never full keys)
  DELETE /keys/{prefix}     — revoke a key immediately (sets revoked_at)
  POST   /keys/{prefix}/rotate — issue new secret for same prefix; old key invalid

All routes require a valid authenticated session (JWT or existing API key).
Admin scope (admin:*) is required for listing/revoking other users' keys.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from dependencies import get_db
from database.models import ApiKey
from services.auth_service import (
    get_current_user_required,
    create_api_key,
    generate_api_key,
    _sha256_key,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/keys", tags=["Key Management"])


# ---------------------------------------------------------------------------
# Request / Response schemas
# ---------------------------------------------------------------------------

class CreateKeyRequest(BaseModel):
    name: Optional[str] = Field(None, description="Human-readable label for this key")
    scopes: Optional[List[str]] = Field(None, description="Permission scopes e.g. ['inference:read']")


class KeySummary(BaseModel):
    prefix:       str
    name:         Optional[str]
    scopes:       List[str]
    created_at:   datetime
    last_used_at: Optional[datetime]
    revoked_at:   Optional[datetime]
    expires_at:   Optional[datetime]


class CreateKeyResponse(BaseModel):
    full_key: str = Field(..., description="Full API key — shown ONCE, store securely")
    prefix:   str
    scopes:   List[str]
    message:  str = "Store this key securely. It will NOT be shown again."


class RotateKeyResponse(BaseModel):
    full_key:    str = Field(..., description="New full API key — shown ONCE")
    prefix:      str
    old_revoked: bool


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

async def _get_own_key(db: AsyncSession, prefix: str, user_id: str) -> ApiKey:
    """Fetch a key belonging to user_id, or raise 404."""
    stmt = (
        select(ApiKey)
        .where(ApiKey.key_prefix == prefix)
        .where(ApiKey.user_id == int(user_id) if user_id.isdigit() else ApiKey.user_id == user_id)
        .where(ApiKey.revoked_at.is_(None))
    )
    res  = await db.execute(stmt)
    key  = res.scalars().first()
    if key is None:
        raise HTTPException(status_code=404, detail=f"Active key with prefix '{prefix}' not found")
    return key


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.post("", response_model=CreateKeyResponse, status_code=status.HTTP_201_CREATED)
async def create_key(
    body:    CreateKeyRequest,
    request: Request,
    db:      AsyncSession = Depends(get_db),
    user_id: str = Depends(get_current_user_required),
):
    """Create a new API key for the authenticated user.

    Returns the full key **exactly once**. The plaintext key is never stored.
    """
    full_key, prefix, key_row = await create_api_key(
        db=db,
        user_id=user_id,
        name=body.name,
        scopes=body.scopes,
        created_by_ip=request.client.host if request.client else None,
        user_agent_hint=request.headers.get("user-agent"),
    )
    logger.info("key_management.created user_id=%s prefix=%s scopes=%s", user_id, prefix, key_row.scopes)
    return CreateKeyResponse(
        full_key=full_key,
        prefix=prefix,
        scopes=key_row.scopes or [],
    )


@router.get("", response_model=List[KeySummary])
async def list_keys(
    db:      AsyncSession = Depends(get_db),
    user_id: str = Depends(get_current_user_required),
):
    """List all active API keys for the current user (prefixes only)."""
    stmt = (
        select(ApiKey)
        .where(ApiKey.revoked_at.is_(None))
    )
    # Filter by user_id — handle both int and string user IDs
    try:
        uid = int(user_id)
        stmt = stmt.where(ApiKey.user_id == uid)
    except (ValueError, TypeError):
        stmt = stmt.where(ApiKey.user_id == user_id)

    res  = await db.execute(stmt)
    keys = res.scalars().all()
    return [
        KeySummary(
            prefix=k.key_prefix,
            name=k.name,
            scopes=k.scopes or [],
            created_at=k.created_at,
            last_used_at=k.last_used_at,
            revoked_at=k.revoked_at,
            expires_at=k.expires_at,
        )
        for k in keys
    ]


@router.delete("/{prefix}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def revoke_key(
    prefix:  str,
    db:      AsyncSession = Depends(get_db),
    user_id: str = Depends(get_current_user_required),
):
    """Revoke an API key immediately. The key will be rejected on all subsequent requests."""
    key = await _get_own_key(db, prefix, user_id)
    key.revoked_at = datetime.now(timezone.utc)
    await db.commit()
    logger.warning("key_management.revoked user_id=%s prefix=%s", user_id, prefix)


@router.post("/{prefix}/rotate", response_model=RotateKeyResponse)
async def rotate_key(
    prefix:  str,
    request: Request,
    db:      AsyncSession = Depends(get_db),
    user_id: str = Depends(get_current_user_required),
):
    """Rotate an API key: immediately revoke the old secret and issue a new one
    with the same scopes and name.  The new full key is returned **once**.
    """
    # 1. Revoke old key
    old_key = await _get_own_key(db, prefix, user_id)
    old_key.revoked_at = datetime.now(timezone.utc)
    await db.flush()

    # 2. Issue new key with same metadata
    full_key, new_prefix, new_row = await create_api_key(
        db=db,
        user_id=user_id,
        name=old_key.name,
        scopes=old_key.scopes,
        created_by_ip=request.client.host if request.client else None,
        user_agent_hint=request.headers.get("user-agent"),
    )
    await db.commit()

    logger.warning(
        "key_management.rotated user_id=%s old_prefix=%s new_prefix=%s",
        user_id, prefix, new_prefix,
    )
    return RotateKeyResponse(
        full_key=full_key,
        prefix=new_prefix,
        old_revoked=True,
    )
