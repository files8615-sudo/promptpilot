"""Durable job processor skeleton using PostgreSQL advisory locks.

This module provides a minimal DurableJobProcessor that acquires Postgres
advisory locks for per-job exclusivity, updates job status fields, renews
heartbeats, and recovers orphaned jobs.

It expects a `job_queue` table with at least the following columns:
- id UUID PRIMARY KEY
- status VARCHAR
- reserved_at TIMESTAMP
- last_heartbeat TIMESTAMP
- worker_pid INT

Note: This is a skeleton for migration; production systems should add
fencing tokens, idempotency enforcement, and thorough testing/migrations.
"""
import asyncio
import logging
import time
import os
from typing import Optional
from datetime import datetime, timedelta

from sqlalchemy import text
from database.models import AsyncSessionLocal

logger = logging.getLogger(__name__)


def _uuid_to_advisory_key(uuid_str: str) -> int:
    """Convert a UUID string to a signed 64-bit integer for advisory locks.

    This simple conversion uses Python's int() on the hex form and then
    reduces to signed 63-bit range to be safe for Postgres advisory lock API.
    """
    try:
        import uuid as _uuid
        u = _uuid.UUID(uuid_str)
        i = u.int & ((1 << 63) - 1)
        return i
    except Exception:
        # Fallback: hash of string
        return abs(hash(uuid_str)) & ((1 << 63) - 1)


class DurableJobProcessor:
    def __init__(self, session_factory=AsyncSessionLocal, lease_seconds: int = 60):
        self.session_factory = session_factory
        self.lease_seconds = lease_seconds
        self._renew_tasks = {}

    async def try_reserve(self, job_id: str, worker_pid: Optional[int] = None) -> bool:
        """Attempt to reserve the job by acquiring an advisory lock and marking it reserved.

        Returns True if reserved by this caller; False otherwise.
        """
        key = _uuid_to_advisory_key(job_id)
        async with self.session_factory() as session:
            # Try to acquire advisory lock (non-blocking)
            try:
                res = await session.execute(text("SELECT pg_try_advisory_lock(:k) AS got"), {"k": key})
                got = res.scalar()
            except Exception as exc:
                logger.exception("Advisory lock attempt failed: %s", exc)
                return False

            if not got:
                return False

            # Mark job reserved in DB and set heartbeat
            now = datetime.utcnow()
            try:
                await session.execute(
                    text(
                        "UPDATE job_queue SET status='reserved', reserved_at=NOW(), last_heartbeat=NOW(), worker_pid=:pid WHERE id = :jid"
                    ),
                    {"pid": worker_pid or os.getpid(), "jid": job_id},
                )
                await session.commit()
            except Exception as exc:
                logger.exception("Failed to mark job %s reserved: %s", job_id, exc)
                # release lock if marking failed
                try:
                    await session.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
                    await session.commit()
                except Exception:
                    pass
                return False

        # Start lease renew task
        task = asyncio.create_task(self._renew_lease_loop(job_id, key))
        self._renew_tasks[job_id] = task
        return True

    async def _renew_lease_loop(self, job_id: str, key: int):
        try:
            while True:
                await asyncio.sleep(self.lease_seconds / 3.0)
                try:
                    async with self.session_factory() as session:
                        await session.execute(
                            text("UPDATE job_queue SET last_heartbeat = NOW() WHERE id = :jid"),
                            {"jid": job_id},
                        )
                        await session.commit()
                except Exception as exc:
                    logger.warning("Failed to renew lease for %s: %s", job_id, exc)
        except asyncio.CancelledError:
            logger.info("Lease renew loop cancelled for %s", job_id)
            raise

    async def commit_and_release(self, job_id: str):
        """Mark job as committed/finished and release advisory lock."""
        key = _uuid_to_advisory_key(job_id)
        # Cancel renew task if present
        task = self._renew_tasks.pop(job_id, None)
        if task:
            task.cancel()
            try:
                await task
            except Exception:
                pass

        async with self.session_factory() as session:
            try:
                await session.execute(
                    text("UPDATE job_queue SET status='committed', updated_at=NOW() WHERE id = :jid"),
                    {"jid": job_id},
                )
                await session.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
                await session.commit()
            except Exception as exc:
                logger.exception("Failed to commit/release job %s: %s", job_id, exc)

    async def release_without_commit(self, job_id: str):
        """Release advisory lock and set job back to queued if needed."""
        key = _uuid_to_advisory_key(job_id)
        task = self._renew_tasks.pop(job_id, None)
        if task:
            task.cancel()
            try:
                await task
            except Exception:
                pass
        async with self.session_factory() as session:
            try:
                await session.execute(
                    text("UPDATE job_queue SET status='queued', reserved_at=NULL, worker_pid=NULL WHERE id = :jid"),
                    {"jid": job_id},
                )
                await session.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
                await session.commit()
            except Exception as exc:
                logger.exception("Failed to release job %s: %s", job_id, exc)

    async def recover_orphaned(self, threshold_seconds: int = 120) -> int:
        """Scan for orphaned reserved jobs and move them back to queued.

        Returns number of recovered jobs.
        """
        cutoff = datetime.utcnow() - timedelta(seconds=threshold_seconds)
        async with self.session_factory() as session:
            try:
                res = await session.execute(
                    text(
                        "SELECT id FROM job_queue WHERE status='reserved' AND last_heartbeat < :cutoff"
                    ),
                    {"cutoff": cutoff},
                )
                rows = res.fetchall()
                ids = [r[0] for r in rows]
                if not ids:
                    return 0

                await session.execute(
                    text(
                        "UPDATE job_queue SET status='queued', reserved_at=NULL, worker_pid=NULL WHERE id = ANY(:ids)"
                    ),
                    {"ids": ids},
                )
                await session.commit()
                logger.info("Recovered %d orphaned jobs", len(ids))
                return len(ids)
            except Exception as exc:
                logger.exception("Failed to recover orphaned jobs: %s", exc)
                return 0
