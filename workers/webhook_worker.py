import asyncio
import logging
from sqlalchemy import select
from database.models import AsyncSessionLocal, ProcessedWebhook
from services.payments.webhook_processors import RazorpayWebhookProcessor, StripeWebhookProcessor

logger = logging.getLogger(__name__)

async def process_pending_webhooks():
    """
    Polls the ProcessedWebhook table for pending events and processes them.
    ISSUE-22: Outbox Pattern for Webhooks (Async Processing)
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
                logger.info(f"Processing webhook {webhook.event_id} from {webhook.provider}")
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
                    logger.info(f"Successfully processed webhook {webhook.event_id}")

                except Exception as e:
                    await db.rollback()
                    logger.error(f"Failed to process webhook {webhook.event_id}: {e}", exc_info=True)
                    # We need to re-fetch to update status since rollback cleared our object state
                    async with AsyncSessionLocal() as error_db:
                        err_stmt = select(ProcessedWebhook).where(ProcessedWebhook.id == webhook.id)
                        err_res = await error_db.execute(err_stmt)
                        err_webhook = err_res.scalars().first()
                        if err_webhook:
                            err_webhook.status = "failed"
                            err_webhook.error_msg = str(e)
                            await error_db.commit()

        except _SAOperationalError as e:
            # Table may not exist yet in dev/test environments where migrations
            # haven't been applied.  Log at WARNING (not ERROR) to avoid
            # spurious Sentry alerts; the worker will retry on the next poll cycle.
            err_msg = str(e).lower()
            if "no such table" in err_msg or "does not exist" in err_msg:
                logger.warning(
                    "webhook_worker: processed_webhooks table not found — "
                    "run 'alembic upgrade head' to apply migrations. Skipping cycle."
                )
            else:
                logger.error("Operational DB error in webhook processing loop", exc_info=True)
        except Exception as e:
            logger.error("Error in webhook processing loop", exc_info=True)

async def start_webhook_worker():
    """Starts the background worker for processing async webhooks."""
    logger.info("Starting Async Webhook Worker...")
    while True:
        try:
            await process_pending_webhooks()
        except Exception as e:
            logger.error("Webhook worker loop error", exc_info=True)
        await asyncio.sleep(2)  # Poll every 2 seconds
