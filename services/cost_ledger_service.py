"""
Cost Ledger Service -- v2.1 (Async Queue + Timeout Isolation)

Changes vs v2.0
---------------
* record() is now non-blocking: it enqueues the write to a background
  asyncio queue instead of writing directly to the DB.
* The LLM pipeline is NEVER blocked by a DB write.
* A dedicated background worker (CostLedgerWorker) drains the queue
  and writes to the DB with a configurable timeout.
* record_sync() is retained for contexts that require an await (e.g. tests).
* Timeout protection: DB writes exceeding LEDGER_WRITE_TIMEOUT_SECONDS
  are logged and dropped (cost data is non-critical; availability is critical).

Architecture
------------
    LLM pipeline  ──[enqueue]──▶  asyncio.Queue  ──[worker]──▶  PostgreSQL
                   (non-blocking)                  (async, isolated)
"""
from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import and_, case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import BillingOutbox, CostLedger

logger = logging.getLogger(__name__)

# ── Configuration ──────────────────────────────────────────────
LEDGER_WRITE_TIMEOUT = float(os.getenv("LEDGER_WRITE_TIMEOUT_SECONDS", "5.0"))
LEDGER_QUEUE_MAX = int(os.getenv("LEDGER_QUEUE_MAX_SIZE", "2000"))
LEDGER_BATCH_FLUSH_INTERVAL = float(os.getenv("LEDGER_FLUSH_INTERVAL_SECONDS", "2.0"))
BILLING_OUTBOX_RETENTION = timedelta(hours=24)
BILLING_OUTBOX_RETRY_DELAYS = (1, 10, 60, 300, 3600)
BILLING_OUTBOX_RECONCILE_INTERVAL = float(os.getenv("BILLING_OUTBOX_RECONCILE_INTERVAL_SECONDS", "30.0"))
BILLING_OUTBOX_RECONCILE_LIMIT = int(os.getenv("BILLING_OUTBOX_RECONCILE_LIMIT", "100"))


@dataclass
class CostLedgerEntry:
    request_id: str
    org_id: int
    user_id: Optional[int]
    organization_id: Optional[int]
    workflow_profile: str
    trace_id: Optional[str]
    task_status: str
    model_cost_usd: float
    retry_cost_usd: float
    evaluation_cost_usd: float
    cache_miss_impact_usd: float
    total_cost_usd: float
    retry_count: int
    fallback_used: bool
    cache_hit: bool
    failure_reason: Optional[str]
    cost_breakdown: dict[str, Any]


# ── In-process queue ───────────────────────────────────────────
_worker_task: Optional[asyncio.Task] = None
_outbox_reconciler_task: Optional[asyncio.Task] = None


def _write_to_dlq(entry: CostLedgerEntry):
    """Write to durable billing outbox table instead of local file.
    
    This is the FALLBACK path when the async queue is full or times out.
    Entries are persisted to BillingOutbox and processed by background reconciliation.
    """
    async def _persist_to_outbox():
        from database.models import AsyncSessionLocal
        async with AsyncSessionLocal() as db:
            try:
                await persist_failed_cost_ledger_entry(db, entry)
                logger.info(f"Persisted failed ledger entry to BillingOutbox: request_id={entry.request_id}")
            except Exception as e:
                logger.critical(f"Failed to write to BillingOutbox for request_id={entry.request_id}: {e}")
    
    try:
        # Try async write to database outbox
        asyncio.create_task(_persist_to_outbox())
    except Exception as e:
        # If even that fails, fall back to local file for emergency logging
        try:
            import json
            import os
            os.makedirs("scratch", exist_ok=True)
            with open("scratch/ledger_dlq.jsonl", "a") as f:
                f.write(json.dumps(asdict(entry)) + "\n")
            logger.warning(f"Persisted to local DLQ file as last resort: request_id={entry.request_id}")
        except Exception as e2:
            logger.critical(f"CRITICAL: Failed to write to both BillingOutbox and local DLQ: {e2}")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def billing_outbox_retry_delay(retry_count: int) -> timedelta:
    """Return the delay before the next outbox reconciliation attempt."""
    if retry_count <= 0:
        return timedelta(seconds=0)
    delay_index = min(retry_count - 1, len(BILLING_OUTBOX_RETRY_DELAYS) - 1)
    return timedelta(seconds=BILLING_OUTBOX_RETRY_DELAYS[delay_index])


def is_billing_outbox_retry_due(row: BillingOutbox, now: Optional[datetime] = None) -> bool:
    """True when an unprocessed outbox row is still retained and past its retry delay."""
    if row.processed_at is not None:
        return False

    now = now or _utcnow()
    created_at = row.created_at or now
    age = now - created_at
    if age > BILLING_OUTBOX_RETENTION:
        return False
    return age >= billing_outbox_retry_delay(int(row.retry_count or 0))


def _entry_from_json(entry_json: dict[str, Any]) -> CostLedgerEntry:
    field_names = {field.name for field in fields(CostLedgerEntry)}
    return CostLedgerEntry(**{key: entry_json[key] for key in field_names if key in entry_json})


async def persist_failed_cost_ledger_entry(db: AsyncSession, entry: CostLedgerEntry) -> BillingOutbox:
    """
    Persist a failed ledger write to the durable billing outbox.

    The outbox is unique on (org_id, request_id), so duplicate fallback writes return
    the existing row instead of creating duplicate reconciliation work.
    """
    row = BillingOutbox(
        org_id=entry.org_id,
        request_id=entry.request_id,
        entry_json=asdict(entry),
        retry_count=0,
    )
    db.add(row)
    try:
        await db.commit()
        await db.refresh(row)
        return row
    except IntegrityError:
        await db.rollback()
        existing = await _find_billing_outbox_row(db, org_id=entry.org_id, request_id=entry.request_id)
        if existing:
            return existing
        raise
    except Exception:
        await db.rollback()
        raise


async def _find_billing_outbox_row(
    db: AsyncSession,
    *,
    org_id: Optional[int],
    request_id: str,
) -> Optional[BillingOutbox]:
    query = select(BillingOutbox).where(BillingOutbox.request_id == request_id)
    if org_id is None:
        query = query.filter(BillingOutbox.org_id.is_(None))
    else:
        query = query.filter(BillingOutbox.org_id == org_id)
    return (await db.execute(query)).scalars().first()


async def reconcile_billing_outbox(
    db: AsyncSession,
    *,
    limit: int = 100,
    now: Optional[datetime] = None,
) -> dict[str, int]:
    """
    Reconcile a bounded slice of pending billing outbox rows into CostLedger.

    CostLedgerService.record() is idempotent by (org_id, request_id), so replaying the
    same outbox row is safe. Failed rows keep their pending status and receive an
    incremented retry_count plus the latest error message.
    """
    now = now or _utcnow()
    result = await db.execute(
        select(BillingOutbox)
        .where(BillingOutbox.processed_at.is_(None))
        .order_by(BillingOutbox.created_at.asc(), BillingOutbox.id.asc())
        .limit(max(1, int(limit)))
    )
    rows = result.scalars().all()

    processed = 0
    failed = 0
    skipped = 0
    for row in rows:
        row_id = row.id
        if not is_billing_outbox_retry_due(row, now=now):
            skipped += 1
            continue

        try:
            entry = _entry_from_json(row.entry_json or {})
            await CostLedgerService(db).record(entry)
            row.processed_at = now
            row.last_error = None
            await db.commit()
            processed += 1
        except Exception as exc:
            await db.rollback()
            retry_row = await db.get(BillingOutbox, row_id)
            if retry_row is not None and retry_row.processed_at is None:
                retry_row.retry_count = int(retry_row.retry_count or 0) + 1
                retry_row.last_error = str(exc)[:255]
                await db.commit()
                failed += 1

    return {"processed": processed, "failed": failed, "skipped": skipped}


async def pending_billing_outbox_count(db: AsyncSession) -> int:
    result = await db.execute(
        select(func.count(BillingOutbox.id)).where(BillingOutbox.processed_at.is_(None))
    )
    return int(result.scalar_one() or 0)

STREAM_COST_LEDGER = "billing:cost_ledger"
STREAM_MAXLEN = int(os.getenv("LEDGER_STREAM_MAXLEN", "10000"))
CONSUMER_GROUP = "cost_ledger_worker"
CONSUMER_NAME = "worker-1"

async def _write_entry(entry: CostLedgerEntry) -> None:
    """Write a single ledger entry to the DB with timeout protection."""
    try:
        from database.models import AsyncSessionLocal
        async with AsyncSessionLocal() as db:
            await CostLedgerService(db).record(entry)
    except Exception as exc:
        logger.error(
            "CostLedger: DB write failed for request_id=%s: %s",
            entry.request_id, exc,
        )
        try:
            from database.models import AsyncSessionLocal
            async with AsyncSessionLocal() as db:
                await persist_failed_cost_ledger_entry(db, entry)
        except Exception as outbox_exc:
            logger.critical(
                "CostLedger: failed to persist DB write failure to BillingOutbox "
                "for request_id=%s: %s",
                entry.request_id,
                outbox_exc,
            )

async def enqueue_ledger_entry(entry: CostLedgerEntry) -> bool:
    """
    Enqueue a cost ledger entry for asynchronous DB write via Redis Streams.
    """
    import json
    from services.redis_client_wrapper import get_redis_wrapper
    wrapper = get_redis_wrapper()
    redis = wrapper.get_raw_client()
    
    if not redis:
        logger.critical("CostLedger: Redis unavailable, writing to DLQ for request_id=%s", entry.request_id)
        _write_to_dlq(entry)
        return False

    try:
        data = asdict(entry)
        # Serialize all values to string for Redis stream
        flat_data = {
            k: json.dumps(v) if isinstance(v, dict) else str(v) if v is not None else ""
            for k, v in data.items()
        }
        await redis.xadd(STREAM_COST_LEDGER, flat_data, maxlen=STREAM_MAXLEN, approximate=True)
        return True
    except Exception as exc:
        logger.critical("CostLedger: Redis xadd failed: %s, writing to DLQ for request_id=%s", exc, entry.request_id)
        _write_to_dlq(entry)
        return False


async def _ledger_worker_loop() -> None:
    """
    Background worker that drains the cost ledger Redis stream and writes to the DB.
    Runs as a long-lived asyncio task -- started during application lifespan.
    """
    from services.redis_client_wrapper import get_redis_wrapper
    import json
    
    logger.info("CostLedger worker started (stream=%s, write_timeout=%.1fs)", STREAM_COST_LEDGER, LEDGER_WRITE_TIMEOUT)
    wrapper = get_redis_wrapper()
    
    # Wait for Redis to be available
    while not wrapper.health.is_available:
        await asyncio.sleep(1)
        
    redis = wrapper.get_raw_client()
    try:
        await redis.xgroup_create(STREAM_COST_LEDGER, CONSUMER_GROUP, id="$", mkstream=True)
    except Exception as exc:
        if "BUSYGROUP" not in str(exc):
            logger.warning("CostLedger: Failed to create consumer group: %s", exc)

    while True:
        try:
            messages = await redis.xreadgroup(
                CONSUMER_GROUP, CONSUMER_NAME, {STREAM_COST_LEDGER: ">"},
                count=10, block=int(LEDGER_BATCH_FLUSH_INTERVAL * 1000)
            )
        except asyncio.CancelledError:
            logger.info("CostLedger worker shutting down")
            break
        except Exception as exc:
            logger.error("CostLedger worker: redis read error: %s", exc)
            await asyncio.sleep(1)
            continue
            
        if not messages:
            continue
            
        for stream_name, entries in messages:
            for msg_id, fields in entries:
                try:
                    # Deserialize fields
                    data = {}
                    for field in CostLedgerEntry.__dataclass_fields__:
                        val = fields.get(field.encode(), b"").decode()
                        if not val:
                            data[field] = None
                        elif field == "cost_breakdown":
                            data[field] = json.loads(val)
                        elif field in ("fallback_used", "cache_hit"):
                            data[field] = val.lower() == "true"
                        elif field in ("retry_count", "org_id", "user_id", "organization_id"):
                            data[field] = int(val)
                        elif field.endswith("_usd"):
                            data[field] = float(val)
                        else:
                            data[field] = val
                            
                    entry = CostLedgerEntry(**data)
                    await asyncio.wait_for(_write_entry(entry), timeout=LEDGER_WRITE_TIMEOUT)
                    await redis.xack(STREAM_COST_LEDGER, CONSUMER_GROUP, msg_id)
                except asyncio.TimeoutError:
                    logger.warning("CostLedger: DB write timed out for %s, will retry", msg_id)
                except Exception as exc:
                    logger.error("CostLedger worker: failed to process msg_id=%s: %s", msg_id, exc)


def start_ledger_worker() -> asyncio.Task:
    """
    Start the background ledger writer task.
    Call this from the application lifespan startup hook.
    """
    global _worker_task
    if _worker_task is None or _worker_task.done():
        _worker_task = asyncio.create_task(_ledger_worker_loop(), name="cost_ledger_worker")
        logger.info("CostLedger: background writer task started")
    return _worker_task


def stop_ledger_worker() -> None:
    """
    Cancel the background ledger writer.
    Call from application lifespan shutdown hook.
    """
    global _worker_task
    if _worker_task and not _worker_task.done():
        _worker_task.cancel()
        _worker_task = None
        logger.info("CostLedger: background writer task cancelled")


async def _billing_outbox_reconciler_loop() -> None:
    """Periodically move pending BillingOutbox rows into CostLedger."""
    logger.info(
        "BillingOutbox reconciler started (interval=%.1fs, limit=%d)",
        BILLING_OUTBOX_RECONCILE_INTERVAL,
        BILLING_OUTBOX_RECONCILE_LIMIT,
    )
    from database.models import AsyncSessionLocal

    while True:
        try:
            async with AsyncSessionLocal() as db:
                stats = await reconcile_billing_outbox(db, limit=BILLING_OUTBOX_RECONCILE_LIMIT)
                if stats.get("processed") or stats.get("failed"):
                    logger.info("BillingOutbox reconciliation stats: %s", stats)
        except asyncio.CancelledError:
            logger.info("BillingOutbox reconciler shutting down")
            break
        except Exception as exc:
            logger.error("BillingOutbox reconciliation loop error: %s", exc)

        await asyncio.sleep(BILLING_OUTBOX_RECONCILE_INTERVAL)


def start_billing_outbox_reconciler() -> asyncio.Task:
    """Start the durable billing outbox reconciler."""
    global _outbox_reconciler_task
    if _outbox_reconciler_task is None or _outbox_reconciler_task.done():
        _outbox_reconciler_task = asyncio.create_task(
            _billing_outbox_reconciler_loop(),
            name="billing_outbox_reconciler",
        )
    return _outbox_reconciler_task


def stop_billing_outbox_reconciler() -> None:
    """Cancel the durable billing outbox reconciler."""
    global _outbox_reconciler_task
    if _outbox_reconciler_task and not _outbox_reconciler_task.done():
        _outbox_reconciler_task.cancel()
        _outbox_reconciler_task = None
        logger.info("BillingOutbox reconciler task cancelled")


# ── CostLedgerService (DB session-scoped) ──────────────────────

class CostLedgerService:
    """
    DB-session-scoped service for direct (synchronous-style) ledger writes.

    For the LLM hot path, use enqueue_ledger_entry() instead.
    record() here is retained for admin tooling, reconciliation jobs,
    and test code that needs to await the write.
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    async def record(self, entry: CostLedgerEntry) -> CostLedger:
        """
        Write a ledger entry directly (blocks until DB confirms).
        NOT suitable for the LLM request path -- use enqueue_ledger_entry().
        Has timeout protection to prevent indefinite blocking.
        """
        existing = await self._find_existing(entry)
        if existing:
            return existing

        row = CostLedger(
            request_id=entry.request_id,
            trace_id=entry.trace_id,
            user_id=entry.user_id,
            organization_id=entry.organization_id,
            org_id=entry.org_id,
            workflow_profile=entry.workflow_profile or "general",
            task_status=entry.task_status,
            model_cost_usd=max(0.0, float(entry.model_cost_usd or 0.0)),
            retry_cost_usd=max(0.0, float(entry.retry_cost_usd or 0.0)),
            evaluation_cost_usd=max(0.0, float(entry.evaluation_cost_usd or 0.0)),
            cache_miss_impact_usd=max(0.0, float(entry.cache_miss_impact_usd or 0.0)),
            total_cost_usd=max(0.0, float(entry.total_cost_usd or 0.0)),
            retry_count=max(0, int(entry.retry_count or 0)),
            fallback_used=bool(entry.fallback_used),
            cache_hit=bool(entry.cache_hit),
            failure_reason=entry.failure_reason,
            cost_breakdown=entry.cost_breakdown or {},
        )
        self.db.add(row)
        try:
            await asyncio.wait_for(self.db.commit(), timeout=LEDGER_WRITE_TIMEOUT)
            await self.db.refresh(row)
        except IntegrityError:
            await self.db.rollback()
            existing = await self._find_existing(entry)
            if existing:
                return existing
            raise
        except asyncio.TimeoutError:
            logger.warning(
                "CostLedgerService.record: DB commit timed out after %.1fs for request_id=%s",
                LEDGER_WRITE_TIMEOUT, entry.request_id,
            )
            await self.db.rollback()
            raise
        return row

    async def _find_existing(self, entry: CostLedgerEntry) -> Optional[CostLedger]:
        query = select(CostLedger).filter(CostLedger.request_id == entry.request_id)
        if entry.org_id is None:
            query = query.filter(CostLedger.org_id.is_(None))
        else:
            query = query.filter(CostLedger.org_id == entry.org_id)
        result = await self.db.execute(query)
        return result.scalars().first()

    async def aggregate(
        self,
        *,
        org_id: int,
        user_id: Optional[int] = None,
        workflow_profile: Optional[str] = None,
        start_at: Optional[datetime] = None,
        end_at: Optional[datetime] = None,
    ) -> dict[str, Any]:
        filters = [CostLedger.org_id == int(org_id)]
        if user_id is not None:
            filters.append(CostLedger.user_id == int(user_id))
        if workflow_profile:
            filters.append(CostLedger.workflow_profile == workflow_profile)
        if start_at is not None:
            filters.append(CostLedger.created_at >= start_at)
        if end_at is not None:
            filters.append(CostLedger.created_at <= end_at)

        where_clause = and_(*filters)
        success_case = case((CostLedger.task_status == "success", 1), else_=0)
        failure_case = case((CostLedger.task_status != "success", 1), else_=0)
        retry_case = case((CostLedger.retry_count > 0, 1), else_=0)
        fallback_case = case((CostLedger.fallback_used.is_(True), 1), else_=0)

        query = select(
            func.count(CostLedger.id).label("total_requests"),
            func.sum(success_case).label("successful_requests"),
            func.sum(failure_case).label("failed_requests"),
            func.sum(retry_case).label("requests_with_retries"),
            func.sum(fallback_case).label("fallback_requests"),
            func.sum(CostLedger.retry_count).label("retry_attempts"),
            func.sum(CostLedger.model_cost_usd).label("model_cost_usd"),
            func.sum(CostLedger.retry_cost_usd).label("retry_cost_usd"),
            func.sum(CostLedger.evaluation_cost_usd).label("evaluation_cost_usd"),
            func.sum(CostLedger.cache_miss_impact_usd).label("cache_miss_impact_usd"),
            func.sum(CostLedger.total_cost_usd).label("total_cost_usd"),
        ).where(where_clause)

        row = (await self.db.execute(query)).mappings().first() or {}
        total_requests = int(row.get("total_requests") or 0)
        successful_requests = int(row.get("successful_requests") or 0)
        failed_requests = int(row.get("failed_requests") or 0)
        requests_with_retries = int(row.get("requests_with_retries") or 0)
        fallback_requests = int(row.get("fallback_requests") or 0)

        total_cost_usd = float(row.get("total_cost_usd") or 0.0)
        retry_attempts = int(row.get("retry_attempts") or 0)
        retry_rate_pct = (requests_with_retries / max(1, total_requests)) * 100.0
        failure_rate_pct = (failed_requests / max(1, total_requests)) * 100.0
        fallback_rate_pct = (fallback_requests / max(1, total_requests)) * 100.0
        cost_per_successful_task_usd = total_cost_usd / max(1, successful_requests)

        return {
            "scope": {
                "org_id": int(org_id),
                "user_id": int(user_id) if user_id is not None else None,
                "workflow_profile": workflow_profile,
                "start_at": start_at.isoformat() if start_at else None,
                "end_at": end_at.isoformat() if end_at else None,
            },
            "request_metrics": {
                "total_requests": total_requests,
                "successful_requests": successful_requests,
                "failed_requests": failed_requests,
                "retry_attempts": retry_attempts,
                "requests_with_retries": requests_with_retries,
                "retry_rate_pct": round(retry_rate_pct, 2),
                "failure_rate_pct": round(failure_rate_pct, 2),
                "fallback_usage_pct": round(fallback_rate_pct, 2),
            },
            "business_cost_metrics": {
                "model_cost_usd": round(float(row.get("model_cost_usd") or 0.0), 8),
                "retry_cost_usd": round(float(row.get("retry_cost_usd") or 0.0), 8),
                "evaluation_cost_usd": round(float(row.get("evaluation_cost_usd") or 0.0), 8),
                "cache_miss_impact_usd": round(float(row.get("cache_miss_impact_usd") or 0.0), 8),
                "total_cost_usd": round(total_cost_usd, 8),
                "cost_per_successful_task_usd": round(cost_per_successful_task_usd, 8),
            },
        }


def estimated_evaluation_cost_usd() -> float:
    return float(os.getenv("EVALUATION_COST_USD_PER_REQUEST", "0.0"))
