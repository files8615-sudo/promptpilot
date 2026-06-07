"""
services/audit_service.py — P1-3: Key Fingerprinting + Audit Trails

Records every API key usage to api_key_audit_log (append-only).
Called by the API key validation path on every authenticated request.

Usage:
    await record_key_usage(
        key_prefix="abcd1234",
        user_id="user-uuid",
        ip="1.2.3.4",
        user_agent="curl/7.x",
        endpoint="/api/v1/optimize",
        method="POST",
        success=True,
    )
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


async def record_key_usage(
    db: AsyncSession,
    key_prefix: str,
    user_id: Optional[str],
    ip: Optional[str],
    user_agent: Optional[str],
    endpoint: str,
    method: str,
    success: bool,
) -> None:
    """Append one audit row for every API-key-authenticated request."""
    try:
        from database.models import ApiKeyAuditLog
        entry = ApiKeyAuditLog(
            key_prefix=key_prefix,
            user_id=user_id,
            ip=ip,
            user_agent=(user_agent or "")[:512],
            endpoint=endpoint[:255],
            method=method[:10],
            success=success,
            ts=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        db.add(entry)
        await db.commit()
    except Exception as exc:
        logger.error("audit_service.record_key_usage error: %s", exc)
        try:
            await db.rollback()
        except Exception:
            pass


async def record_key_usage_fire_and_forget(
    key_prefix: str,
    user_id: Optional[str],
    ip: Optional[str],
    user_agent: Optional[str],
    endpoint: str,
    method: str,
    success: bool,
) -> None:
    """Non-blocking audit write — spawns its own DB session."""
    try:
        from database.models import AsyncSessionLocal
        async with AsyncSessionLocal() as db:
            await record_key_usage(
                db, key_prefix, user_id, ip, user_agent, endpoint, method, success
            )
    except Exception as exc:
        logger.error("audit fire-and-forget error: %s", exc)
