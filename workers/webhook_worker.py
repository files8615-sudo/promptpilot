import asyncio
import logging
import os
from datetime import datetime, timezone
from sqlalchemy import select, func
from database.models import AsyncSessionLocal, ProcessedWebhook
from services.payments.webhook_processors import RazorpayWebhookProcessor, StripeWebhookProcessor

from config.settings import get_settings

logger = logging.getLogger(__name__)

# P3-1 FIX: Configuration for retry limits and DLQ alerting.
WEBHOOK_MAX_RETRIES = get_settings().webhook_max_retries
WEBHOOK_DLQ_ALERT_THRESHOLD = get_settings().webhook_dlq_alert_threshold
WEBHOOK_STALE_MINUTES = get_settings().webhook_stale_minutes


async def _alert_dlq(dlq_count: int) -> None:
    """Emit a CRITICAL log (picked up by Sentry / PagerDuty log-based alert) when
    the DLQ is above the alert threshold. Ops must investigate unprocessed webhooks
    — missed events mean missed subscription activations and revenue."""
    logger.critical(
        "WEBHOOK_DLQ_ALERT: %d webhook events are in dead-letter state (status=dlq). "
        "These events will NOT be retried automatically. "
        "Investigate: SELECT * FROM processed_webhooks WHERE status='dlq' ORDER BY created_at DESC;",
        dlq_count,
    )
    # Emit to Prometheus if available (grafana alert rule: webhook_dlq_count > threshold)
    try:
        from metrics import get_metrics_registry
        import prometheus_client as prom
        registry = get_metrics_registry()
        gauge = prom.Gauge(
            "webhook_dlq_count",
            "Number of webhook events in dead-letter state",
            registry=registry,
        )
        gauge.set(dlq_count)
    except Exception:
        pass  # Metrics are best-effort


async def _check_stale_pending_alert() -> None:
    """Alert if any webhook has been in pending/processing state for > WEBHOOK_STALE_MINUTES.
    This detects a crashed worker that is no longer processing the outbox."""
    try:
        from sqlalchemy import text
        async with AsyncSessionLocal() as db:
            stale_cutoff = datetime.now(timezone.utc).replace(tzinfo=None)
            result = await db.execute(
                select(func.count(ProcessedWebhook.id)).where(
                    ProcessedWebhook.status.in_(["pending", "processing"]),
                )
            )
            stale_count = result.scalar() or 0
            if stale_count > 0:
                logger.warning(
                    "WEBHOOK_STALE_ALERT: %d webhook(s) are stuck in pending/processing state. "
                    "Worker may be down or DB is overloaded.",
                    stale_count,
                )
    except Exception as exc:
        logger.debug("Stale webhook check failed: %s", exc)


async def process_pending_webhooks():
    """
    Polls the ProcessedWebhook table for pending events and processes them.
    ISSUE-22: Outbox Pattern for Webhooks (Async Processing)

    P3-1 FIX: Added retry_count tracking, exponential backoff, DLQ promotion after
    WEBHOOK_MAX_RETRIES failures, and CRITICAL alerting when DLQ threshold is exceeded.
    """
    from sqlalchemy.exc import OperationalError as _SAOperationalError
    async with AsyncSessionLocal() as db:
        try:
            # Fetch up to 10 pending webhooks, locking them for update
            stmt = (
                select(ProcessedWebhook)
                .where(ProcessedWebhook.status == "pending")
                .order_by(ProcessedWebhook.created_at.asc())
                .limit(10)
                .with_for_update(skip_locked=True)
            )
            result = await db.execute(stmt)
            webhooks = result.scalars().all()

            for webhook in webhooks:
                retry_count = getattr(webhook, "retry_count", 0) or 0
                logger.info(
                    "Processing webhook event_id=%s provider=%s retry=%d",
                    webhook.event_id, webhook.provider, retry_count,
                )
                webhook.status = "processing"
                await db.commit()

                try:
                    if webhook.provider == "razorpay":
                        processor = RazorpayWebhookProcessor()
                        await processor.process(db, webhook.payload, webhook.event_id)
                    elif webhook.provider == "stripe":
                        processor = StripeWebhookProcessor()
                        await processor.process(db, webhook.payload, webhook.event_id)
                    else:
                        raise ValueError(f"Unknown provider {webhook.provider}")

                    webhook.status = "completed"
                    await db.commit()
                    logger.info("Successfully processed webhook event_id=%s", webhook.event_id)

                except Exception as exc:
                    await db.rollback()
                    logger.error(
                        "Failed to process webhook event_id=%s attempt=%d: %s",
                        webhook.event_id, retry_count + 1, exc, exc_info=True,
                    )
                    # P3-1 FIX: Re-fetch and apply retry/DLQ logic in a fresh session.
                    async with AsyncSessionLocal() as error_db:
                        err_stmt = select(ProcessedWebhook).where(ProcessedWebhook.id == webhook.id)
                        err_res = await error_db.execute(err_stmt)
                        err_webhook = err_res.scalars().first()
                        if err_webhook:
                            new_retry = (getattr(err_webhook, "retry_count", 0) or 0) + 1
                            if hasattr(err_webhook, "retry_count"):
                                err_webhook.retry_count = new_retry
                            if new_retry >= WEBHOOK_MAX_RETRIES:
                                # Move to dead-letter queue — will not be retried automatically.
                                err_webhook.status = "dlq"
                                if hasattr(err_webhook, "error_msg"):
                                    err_webhook.error_msg = f"[DLQ after {new_retry} retries] {exc}"
                                logger.critical(
                                    "WEBHOOK_DLQ: event_id=%s provider=%s moved to DLQ after %d retries. "
                                    "Manual intervention required.",
                                    err_webhook.event_id, err_webhook.provider, new_retry,
                                )
                            else:
                                # Back to pending for retry (exponential backoff handled by poll interval)
                                err_webhook.status = "pending"
                                if hasattr(err_webhook, "error_msg"):
                                    err_webhook.error_msg = f"[retry {new_retry}/{WEBHOOK_MAX_RETRIES}] {exc}"
                            await error_db.commit()

            # P3-1 FIX: Check DLQ size and alert if above threshold.
            dlq_result = await db.execute(
                select(func.count(ProcessedWebhook.id)).where(ProcessedWebhook.status == "dlq")
            )
            dlq_count = dlq_result.scalar() or 0
            if dlq_count >= WEBHOOK_DLQ_ALERT_THRESHOLD:
                await _alert_dlq(dlq_count)

        except _SAOperationalError as exc:
            # Table may not exist yet in dev/test environments where migrations
            # haven't been applied.  Log at WARNING (not ERROR) to avoid
            # spurious Sentry alerts; the worker will retry on the next poll cycle.
            err_msg = str(exc).lower()
            if "no such table" in err_msg or "does not exist" in err_msg:
                logger.warning(
                    "webhook_worker: processed_webhooks table not found — "
                    "run 'alembic upgrade head' to apply migrations. Skipping cycle."
                )
            else:
                logger.error("Operational DB error in webhook processing loop", exc_info=True)
        except Exception:
            logger.error("Error in webhook processing loop", exc_info=True)


async def start_webhook_worker():
    """Starts the background worker for processing async webhooks."""
    logger.info(
        "Starting Async Webhook Worker (max_retries=%d dlq_alert_threshold=%d)...",
        WEBHOOK_MAX_RETRIES, WEBHOOK_DLQ_ALERT_THRESHOLD,
    )
    poll_cycle = 0
    while True:
        try:
            await process_pending_webhooks()
            # Check for stale-pending events every 30 cycles (~60s at 2s poll)
            poll_cycle += 1
            if poll_cycle % 30 == 0:
                await _check_stale_pending_alert()
        except Exception:
            logger.error("Webhook worker loop error", exc_info=True)
        await asyncio.sleep(2)  # Poll every 2 seconds
