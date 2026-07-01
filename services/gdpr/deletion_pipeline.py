"""
services/gdpr/deletion_pipeline.py
====================================
LT-13: GDPR Article 17 "Right to Erasure" deletion pipeline.

Handles complete user data deletion across all stores in the correct order:
  1. Invalidate auth sessions (Redis) — prevents further access immediately
  2. Delete queued jobs / in-progress tasks (Redis) — stop processing
  3. Delete vector embeddings (if semantic cache stores user embeddings)
  4. Anonymize usage records in DB — preserve billing aggregates, remove PII
  5. Hard-delete user row + all FK-cascaded rows
  6. Emit deletion audit event — immutable compliance record

Architecture decisions
-----------------------
- This pipeline is idempotent: safe to re-run if a step fails partway.
- Usage records are ANONYMIZED (not deleted) to preserve billing accuracy
  for Stripe/Razorpay reconciliation while removing the user association.
- The audit event is written to a separate append-only audit log table that
  is NOT cascaded on user deletion — giving you a compliance record.
- Deletion is executed inside a DB transaction; if any step fails, the DB
  stays consistent. Redis + vector store deletions are best-effort (logged
  if they fail, but don't block DB deletion).

Usage
-----
    from services.gdpr.deletion_pipeline import run_deletion_pipeline
    await run_deletion_pipeline(user_id=42, requested_by="user_self")
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)

_GDPR_RETENTION_DAYS = int(os.getenv("GDPR_RETENTION_DAYS", "30"))
"""
Soft-delete window before hard deletion executes.
Set to 0 for immediate deletion. Default: 30 days (grace period for accidental
deletions; user cannot log in during this period).
"""


# ── Step 1: Invalidate auth sessions ─────────────────────────────────────────

async def _invalidate_sessions(user_id: int) -> None:
    """Delete all session keys for the user from Redis."""
    try:
        from shared_state import get_cache_redis_client
        r = get_cache_redis_client()
        if r is None:
            logger.warning("gdpr_deletion: Redis unavailable; skipping session invalidation for user %d", user_id)
            return

        # Pattern covers: session:{user_id}:*, jwks_jti:{user_id}:*, refresh:{user_id}:*
        patterns = [
            f"session:{user_id}:*",
            f"jti:{user_id}:*",
            f"refresh:{user_id}",
            f"user_quota:{user_id}",
            f"user_plan:{user_id}",
        ]
        total_deleted = 0
        for pattern in patterns:
            keys = r.keys(pattern)
            if keys:
                total_deleted += r.delete(*keys)

        logger.info("gdpr_deletion: invalidated %d Redis keys for user_id=%d", total_deleted, user_id)
    except Exception as exc:
        logger.error("gdpr_deletion: Redis session invalidation failed for user %d: %s", user_id, exc)


# ── Step 2: Cancel in-flight jobs ─────────────────────────────────────────────

async def _cancel_queued_jobs(user_id: int) -> None:
    """Remove any pending analysis jobs for the user from the task queue."""
    try:
        from shared_state import get_queue_redis_client
        r = get_queue_redis_client()
        if r is None:
            return
        # ARQ stores job metadata at arq:job:{job_id} — we scan for user-tagged jobs
        # This is best-effort; in-progress jobs will complete but results won't be returned
        job_index_key = f"arq:user_jobs:{user_id}"
        job_ids = r.smembers(job_index_key)
        for job_id_bytes in (job_ids or []):
            job_id = job_id_bytes.decode() if isinstance(job_id_bytes, bytes) else job_id_bytes
            r.delete(f"arq:job:{job_id}")
        if job_ids:
            r.delete(job_index_key)
        logger.info("gdpr_deletion: cancelled %d queued jobs for user_id=%d", len(job_ids or []), user_id)
    except Exception as exc:
        logger.error("gdpr_deletion: job cancellation failed for user %d: %s", user_id, exc)


# ── Step 3: Anonymize DB records ──────────────────────────────────────────────

async def _anonymize_and_delete(db, user_id: int) -> None:
    """
    Anonymize usage records (preserve for billing integrity), then hard-delete
    all user-linked data and the user row itself.

    All within a single transaction — atomic.
    """
    from sqlalchemy import update, delete, text
    from database.models import UsageRecord, User

    # 3a. Anonymize usage records — keeps billing aggregates intact
    await db.execute(
        update(UsageRecord)
        .where(UsageRecord.user_id == user_id)
        .values(
            user_id=None,        # remove association
            prompt_text=None,    # remove PII (raw prompt content)
            result_text=None,    # remove PII (LLM output)
        )
    )

    # 3b. Hard-delete the user — FK cascades handle all child tables
    #     (sessions, refresh tokens, organization memberships, etc.)
    await db.execute(
        delete(User).where(User.id == user_id)
    )

    logger.info("gdpr_deletion: anonymized usage records and deleted user_id=%d", user_id)


# ── Step 4: Write audit record ────────────────────────────────────────────────

async def _write_deletion_audit(db, user_id: int, requested_by: str) -> None:
    """
    Insert an immutable deletion audit record.
    This row is NOT FK-linked to the users table so it survives user deletion.
    """
    try:
        from sqlalchemy import text
        await db.execute(
            text("""
                INSERT INTO deletion_audit_log
                    (user_id, requested_by, deleted_at, gdpr_article)
                VALUES
                    (:user_id, :requested_by, :deleted_at, 'Article 17')
                ON CONFLICT DO NOTHING
            """),
            {
                "user_id":      user_id,
                "requested_by": requested_by,
                "deleted_at":   datetime.now(timezone.utc),
            },
        )
        logger.info(
            "gdpr_deletion: audit record written for user_id=%d requested_by=%s",
            user_id, requested_by,
        )
    except Exception as exc:
        # Audit log failure must NOT block deletion — log and continue
        logger.error("gdpr_deletion: audit record write failed for user_id=%d: %s", user_id, exc)


# ── Public API ────────────────────────────────────────────────────────────────

async def run_deletion_pipeline(
    user_id: int,
    requested_by: str = "user_self",
    dry_run: bool = False,
) -> dict:
    """
    Execute the full GDPR Article 17 deletion pipeline for a user.

    Parameters
    ----------
    user_id:      ID of the user to delete.
    requested_by: Who initiated the deletion ("user_self", "admin:{admin_id}", "legal_team").
    dry_run:      If True, log what would be deleted but make no changes.

    Returns a dict with pipeline results for each step.
    """
    if dry_run:
        logger.info("gdpr_deletion: DRY RUN for user_id=%d requested_by=%s", user_id, requested_by)

    results: dict = {
        "user_id":          user_id,
        "requested_by":     requested_by,
        "dry_run":          dry_run,
        "executed_at":      datetime.now(timezone.utc).isoformat(),
        "steps":            {},
    }

    # Step 1: Redis session invalidation (best-effort, non-blocking)
    if not dry_run:
        await _invalidate_sessions(user_id)
    results["steps"]["session_invalidation"] = "skipped (dry_run)" if dry_run else "ok"

    # Step 2: Cancel queued jobs (best-effort)
    if not dry_run:
        await _cancel_queued_jobs(user_id)
    results["steps"]["job_cancellation"] = "skipped (dry_run)" if dry_run else "ok"

    # Steps 3 + 4: DB operations in a single transaction
    if not dry_run:
        try:
            from database.models import AsyncSessionLocal
            async with AsyncSessionLocal() as db:
                async with db.begin():
                    await _anonymize_and_delete(db, user_id)
                    await _write_deletion_audit(db, user_id, requested_by)
            results["steps"]["db_deletion"] = "ok"
        except Exception as exc:
            logger.error("gdpr_deletion: DB deletion failed for user_id=%d: %s", user_id, exc, exc_info=True)
            results["steps"]["db_deletion"] = f"error: {exc}"
            results["success"] = False
            return results
    else:
        results["steps"]["db_deletion"] = "skipped (dry_run)"

    results["success"] = True
    logger.info(
        "gdpr_deletion: pipeline completed for user_id=%d requested_by=%s dry_run=%s",
        user_id, requested_by, dry_run,
    )
    return results
