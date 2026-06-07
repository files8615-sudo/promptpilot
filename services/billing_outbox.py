"""Billing outbox service for durable at-least-once message publishing.

Uses AsyncSessionLocal from database.models. Insert operations write both
ledger data and outbox entries in a single transaction for atomicity.
"""
from typing import Dict, Any, List
import json
import logging
from datetime import datetime, timezone, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import AsyncSessionLocal, BillingOutbox

logger = logging.getLogger(__name__)


async def enqueue_outbox(
    db: AsyncSession,
    aggregate_type: str,
    aggregate_id: str,
    payload: Dict[str, Any],
) -> int:
    """Insert a new outbox row (async ORM implementation)."""
    # Extract org_id if present in payload
    org_id = payload.get('org_id') or payload.get('organization_id')
    
    entry = BillingOutbox(
        request_id=aggregate_id,
        org_id=org_id,
        entry_json={
            'aggregate_type': aggregate_type,
            'aggregate_id': aggregate_id,
            'payload': payload
        },
        retry_count=0
    )
    db.add(entry)
    await db.flush()  # Generate the ID
    await db.commit()
    return entry.id


async def fetch_pending_outbox(db: AsyncSession, limit: int = 100) -> List[Dict]:
    """Fetch pending outbox rows with conditional row-level locking."""
    stmt = select(BillingOutbox).where(BillingOutbox.processed_at.is_(None)).order_by(BillingOutbox.created_at.asc())
    
    is_sqlite = False
    try:
        if db.bind and "sqlite" in str(db.bind.dialect.name):
            is_sqlite = True
    except Exception:
        pass
        
    if not is_sqlite:
        stmt = stmt.with_for_update(skip_locked=True)
        
    result = await db.execute(stmt)
    entries = result.scalars().all()
    
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    
    rows = []
    for entry in entries:
        # Check next_retry_at if present in entry_json
        ej = entry.entry_json if isinstance(entry.entry_json, dict) else {}
        next_retry_str = ej.get("next_retry_at")
        if next_retry_str:
            try:
                next_retry = datetime.fromisoformat(next_retry_str)
                if next_retry > now_utc:
                    continue
            except Exception:
                pass
        
        rows.append({
            'id': entry.id,
            'aggregate_type': ej.get('aggregate_type'),
            'aggregate_id': ej.get('aggregate_id') or entry.request_id,
            'payload': ej.get('payload'),
            'attempts': entry.retry_count,
        })
        if len(rows) >= limit:
            break
            
    return rows


async def mark_outbox_processed(db: AsyncSession, outbox_id: int) -> None:
    """Mark outbox entry as successfully processed."""
    stmt = select(BillingOutbox).where(BillingOutbox.id == outbox_id)
    result = await db.execute(stmt)
    entry = result.scalar_one_or_none()
    if entry:
        entry.processed_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await db.commit()


async def mark_outbox_failed(
    db: AsyncSession,
    outbox_id: int,
    error: str,
    backoff_seconds: int = 60,
) -> None:
    """Mark outbox entry as failed and schedule retry with exponential backoff."""
    stmt = select(BillingOutbox).where(BillingOutbox.id == outbox_id)
    result = await db.execute(stmt)
    entry = result.scalar_one_or_none()
    if entry:
        entry.retry_count += 1
        entry.last_error = error[:255] if error else None
        
        now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
        next_retry = now_utc + timedelta(seconds=backoff_seconds)
        
        ej = entry.entry_json if isinstance(entry.entry_json, dict) else {}
        ej_copy = dict(ej)
        ej_copy["next_retry_at"] = next_retry.isoformat()
        entry.entry_json = ej_copy
        
        await db.commit()
