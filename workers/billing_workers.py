"""Billing Event Outbox Worker -- Durable At-Least-Once Publishing

This worker:
1. Reads pending outbox rows from the DB (with row-level locking)
2. Publishes them to Redis Streams (billing:usage_events, billing:ledger_writes, billing:notifications)
3. Marks them as processed (or schedules retry with exponential backoff on failure)

Guarantees:
- At-least-once delivery: events are processed from DB before publishing to Redis
- Durability: on crash, unpublished outbox rows remain for retry on restart
- Idempotency: consumer groups handle deduplication if an event is published twice

Streams:
  billing:usage_events    -- raw inference completions (from usage_metering)
  billing:ledger_writes   -- financial + energy ledger entries
  billing:notifications   -- balance alerts, payment confirmations (for WebSocket push)
"""
import asyncio
import json
import logging
import time
from typing import Optional

from database.models import AsyncSessionLocal
from services.billing_outbox import fetch_pending_outbox, mark_outbox_processed, mark_outbox_failed
from shared_state import get_queue_redis_client

logger = logging.getLogger(__name__)

# Stream keys for billing events
STREAM_USAGE_EVENTS = "billing:usage_events"
STREAM_LEDGER_WRITES = "billing:ledger_writes"
STREAM_NOTIFICATIONS = "billing:notifications"


async def publish_to_redis_stream(
    stream_key: str,
    message: dict,
    max_retries: int = 3,
) -> bool:
    """Publish a message to Redis Streams with retry logic.
    
    Returns True if successful, False if exhausted retries.
    """
    r = get_queue_redis_client()
    if r is None:
        logger.warning("Redis unavailable for stream %s", stream_key)
        return False

    for attempt in range(1, max_retries + 1):
        try:
            # Use xadd with maxlen to keep stream bounded
            msg_id = await asyncio.wait_for(
                r.xadd(stream_key, {"data": json.dumps(message, default=str)}, maxlen=10000, approximate=True),
                timeout=0.5,
            )
            logger.debug("Published to %s: msg_id=%s", stream_key, msg_id)
            return True
        except asyncio.TimeoutError:
            logger.warning("Redis timeout on stream %s (attempt %d/%d)", stream_key, attempt, max_retries)
        except Exception as exc:
            logger.warning("Failed to publish to %s (attempt %d/%d): %s", stream_key, attempt, max_retries, exc)

        if attempt < max_retries:
            await asyncio.sleep(0.1 * (2 ** (attempt - 1)))  # exponential backoff

    return False


async def route_outbox_to_stream(outbox_row: dict) -> str:
    """Determine which stream to route the outbox entry to based on aggregate_type."""
    aggregate_type = outbox_row.get("aggregate_type", "unknown")
    
    if aggregate_type == "usage_event":
        return STREAM_USAGE_EVENTS
    elif aggregate_type in ["financial_ledger", "energy_ledger"]:
        return STREAM_LEDGER_WRITES
    elif aggregate_type == "notification":
        return STREAM_NOTIFICATIONS
    else:
        logger.warning("Unknown aggregate_type: %s, routing to default", aggregate_type)
        return STREAM_LEDGER_WRITES


async def process_outbox_batch(batch: list[dict]) -> dict:
    """Process a batch of outbox rows.
    
    Returns a summary: {processed: int, failed: int, errors: []}
    """
    processed = 0
    failed = 0
    errors = []

    async with AsyncSessionLocal() as db:
        for row in batch:
            outbox_id = row["id"]
            try:
                # Route to appropriate stream
                stream_key = await route_outbox_to_stream(row)
                message = row["payload"]
                
                # Attempt to publish (with retries)
                ok = await publish_to_redis_stream(stream_key, message)
                
                if ok:
                    # Mark as processed
                    await mark_outbox_processed(db, outbox_id)
                    processed += 1
                else:
                    # Increment attempts and schedule retry with backoff
                    backoff_secs = min(300, 10 * (2 ** row["attempts"]))  # cap at 5 min
                    await mark_outbox_failed(db, outbox_id, "Redis publish timeout", backoff_seconds=backoff_secs)
                    failed += 1
                    errors.append({"id": outbox_id, "error": "Redis timeout"})
                    
            except Exception as exc:
                logger.exception("Unexpected error processing outbox id=%s", outbox_id)
                backoff_secs = min(300, 10 * (2 ** row["attempts"]))
                await mark_outbox_failed(db, outbox_id, str(exc), backoff_seconds=backoff_secs)
                failed += 1
                errors.append({"id": outbox_id, "error": str(exc)})

    return {
        "processed": processed,
        "failed": failed,
        "errors": errors,
    }


async def run_worker_once(batch_size: int = 100) -> dict:
    """Run one worker iteration: fetch pending outbox, process, and update.
    
    Returns summary of work done.
    """
    async with AsyncSessionLocal() as db:
        rows = await fetch_pending_outbox(db, limit=batch_size)
        logger.info("Fetched %d pending outbox entries", len(rows))

        if not rows:
            return {"processed": 0, "failed": 0, "errors": [], "fetched": 0}

    # Process the batch (DB session closed for the batch processing)
    summary = await process_outbox_batch(rows)
    summary["fetched"] = len(rows)
    return summary


async def run_worker_loop(
    poll_interval: int = 2,
    batch_size: int = 100,
    graceful_shutdown: Optional[asyncio.Event] = None,
) -> None:
    """Main worker loop: continuously process outbox in batches.
    
    Args:
        poll_interval: seconds to wait between polls
        batch_size: max rows to fetch per iteration
        graceful_shutdown: event to signal worker to stop
    """
    logger.info("Billing outbox worker started (poll_interval=%ds, batch_size=%d)", poll_interval, batch_size)
    
    iteration = 0
    while True:
        # Check for graceful shutdown signal
        if graceful_shutdown and graceful_shutdown.is_set():
            logger.info("Graceful shutdown signal received, exiting worker")
            break

        try:
            iteration += 1
            summary = await run_worker_once(batch_size=batch_size)
            
            if summary["fetched"] > 0:
                logger.info(
                    "[Iteration %d] Processed %d, failed %d, fetched %d",
                    iteration,
                    summary["processed"],
                    summary["failed"],
                    summary["fetched"],
                )
                if summary["errors"]:
                    logger.warning("Errors in iteration %d: %s", iteration, summary["errors"][:3])
            
            # Adaptive sleep: if work was done, poll sooner; otherwise back off
            sleep_time = max(0.5, poll_interval / (1 + summary["processed"]))
            await asyncio.sleep(sleep_time)
            
        except Exception:
            logger.exception("Worker loop failure, will retry after %ds", poll_interval)
            await asyncio.sleep(poll_interval)


def main(
    poll_interval: int = 2,
    batch_size: int = 100,
) -> None:
    """Synchronous entry point for the worker (e.g., arq job, Kubernetes pod).
    
    Call this from your worker process. It blocks until interrupted.
    """
    graceful_shutdown = asyncio.Event()
    
    async def _main():
        await run_worker_loop(
            poll_interval=poll_interval,
            batch_size=batch_size,
            graceful_shutdown=graceful_shutdown,
        )
    
    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        logger.info("Worker interrupted, exiting")


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )
    main(poll_interval=2, batch_size=100)
"""
Billing Workers — Component 6 (Phase 3)

Redis Streams consumer workers that process billing events durably.

Workers:
    BillingWorker       — consumes billing:usage_events →
                          writes UsageEvent + EnergyLedger debit + Wallet update
    NotificationWorker  — consumes billing:notifications →
                          broadcasts wallet.updated via WebSocket
    AnalyticsWorker     — consumes billing:usage_events →
                          aggregates profit margin telemetry

Start all workers via: asyncio.gather(*workers)
"""

import asyncio
import logging
from decimal import Decimal
from typing import Optional

from services.billing_event_bus import (
    STREAM_LEDGER, STREAM_NOTIFY, STREAM_USAGE,
    BillingEventBus,
)

logger = logging.getLogger(__name__)

CONSUMER_NAME   = "worker-1"
POLL_COUNT      = 20
POLL_BLOCK_MS   = 2000
MAX_RETRIES     = 3


class BillingWorker:
    """
    Consumes billing:usage_events.
    For each event: writes UsageEvent row → finalizes EnergyReservation →
    updates Wallet cached_balance → publishes wallet notification.
    """

    def __init__(self, bus: BillingEventBus, db_session_factory, redis):
        self._bus = bus
        self._db_factory = db_session_factory
        self._redis = redis
        self._running = False

    async def start(self) -> None:
        self._running = True
        logger.info("BillingWorker: started")
        while self._running:
            try:
                messages = await self._bus.read_usage_events(
                    "billing_worker", CONSUMER_NAME,
                    count=POLL_COUNT, block_ms=POLL_BLOCK_MS,
                )
                for stream_name, entries in (messages or []):
                    for msg_id, fields in entries:
                        await self._process_usage(msg_id, fields)
            except Exception as exc:
                logger.error("BillingWorker: poll error: %s", exc)
                await asyncio.sleep(2)

    async def stop(self) -> None:
        self._running = False

    async def _process_usage(self, msg_id: str, fields: dict) -> None:
        try:
            request_id      = fields.get(b"request_id", b"").decode()
            user_id         = fields.get(b"user_id", b"").decode()
            model           = fields.get(b"model", b"").decode()
            provider        = fields.get(b"provider", b"").decode()
            
            # support unified naming
            raw_in = fields.get(b"tokens_in") or fields.get(b"input_tokens") or b"0"
            input_tokens    = int(raw_in)
            
            raw_out = fields.get(b"tokens_out") or fields.get(b"output_tokens") or b"0"
            output_tokens   = int(raw_out)
            
            cached_tokens   = int(fields.get(b"cached_tokens", b"0") or b"0")
            cost_usd        = Decimal((fields.get(b"estimated_cost_usd") or b"0").decode())
            
            raw_pts = fields.get(b"credits_charged") or fields.get(b"energy_points_used") or b"0"
            energy_pts      = Decimal(raw_pts.decode() or "0")
            
            route_tier      = (fields.get(b"route_tier") or b"").decode()
            
            raw_hit = fields.get(b"cache_hit") or fields.get(b"cache_layer_hit") or b""
            cache_hit       = raw_hit.decode() or None
            
            latency_ms      = int(fields.get(b"latency_ms", b"0") or b"0")
            reservation_id  = (fields.get(b"reservation_id") or b"").decode()
            client_req_id   = (fields.get(b"client_request_id") or b"").decode() or None
            org_id_raw      = (fields.get(b"org_id") or b"").decode()
            risk_score_raw  = (fields.get(b"risk_score") or b"").decode()

            reservation_id  = int(reservation_id) if reservation_id else None
            org_id          = int(org_id_raw) if org_id_raw else None
            risk_score      = int(risk_score_raw) if risk_score_raw else None

            async with self._db_factory() as db:
                # 1. Write usage event (idempotent)
                from services.usage_metering import UsageEventData, get_usage_metering
                await get_usage_metering().record(db, UsageEventData(
                    request_id=request_id, user_id=user_id, model=model,
                    provider=provider, input_tokens=input_tokens,
                    output_tokens=output_tokens, cached_tokens=cached_tokens,
                    estimated_cost_usd=cost_usd, energy_points_used=energy_pts,
                    route_tier=route_tier, cache_layer_hit=cache_hit,
                    latency_ms=latency_ms, org_id=org_id, risk_score=risk_score,
                ))

                # 2. Finalize reservation (writes energy debit + releases hold)
                if reservation_id and client_req_id and energy_pts > 0:
                    from services.reservation_service import get_reservation_service
                    try:
                        await get_reservation_service().finalize(
                            db, reservation_id, energy_pts, client_req_id
                        )
                    except ValueError:
                        logger.warning("BillingWorker: reservation %d not found", reservation_id)

                await db.commit()

                # 3. Read updated balance for notification
                from services.wallet_service import get_wallet_service
                wallet = await get_wallet_service().get_cached_balance(db, user_id)

                # 4. Publish wallet.updated notification
                from services.billing_event_bus import WalletNotificationEvent
                await self._bus.publish_wallet_notification(WalletNotificationEvent(
                    user_id=user_id,
                    new_balance=str(wallet.cached_balance),
                    delta=str(-energy_pts),
                    reason=f"inference:{model}",
                ))

            await self._bus.ack(STREAM_USAGE, "billing_worker", msg_id)
            logger.debug("BillingWorker: processed request_id=%s energy=%s", request_id, energy_pts)

        except Exception as exc:
            logger.error("BillingWorker: failed to process msg_id=%s: %s", msg_id, exc)


class NotificationWorker:
    """
    Consumes billing:notifications → broadcasts wallet.updated via WebSocket.
    """

    def __init__(self, bus: BillingEventBus, websocket_manager):
        self._bus = bus
        self._ws = websocket_manager
        self._running = False

    async def start(self) -> None:
        self._running = True
        logger.info("NotificationWorker: started")
        while self._running:
            try:
                messages = await self._bus.read_notification_events(
                    "notification_worker", CONSUMER_NAME,
                    count=POLL_COUNT, block_ms=POLL_BLOCK_MS,
                )
                for stream_name, entries in (messages or []):
                    for msg_id, fields in entries:
                        await self._process_notification(msg_id, fields)
            except Exception as exc:
                logger.error("NotificationWorker: poll error: %s", exc)
                await asyncio.sleep(2)

    async def stop(self) -> None:
        self._running = False

    async def _process_notification(self, msg_id: str, fields: dict) -> None:
        try:
            # Handle outbox payload wrapped in "data" JSON vs flat fields from BillingEventBus
            if b"data" in fields:
                import json
                payload = json.loads(fields[b"data"].decode())
            else:
                user_id     = fields.get(b"user_id", b"").decode()
                new_balance = fields.get(b"new_balance", b"0").decode()
                delta       = fields.get(b"delta", b"0").decode()
                reason      = fields.get(b"reason", b"").decode()
                timestamp   = fields.get(b"timestamp", b"0").decode()
                
                payload = {
                    "type": "wallet.updated",
                    "user_id": user_id,
                    "new_balance": new_balance,
                    "delta": delta,
                    "reason": reason,
                    "timestamp": timestamp,
                }

            if self._ws:
                user_id_to_notify = payload.get("user_id")
                if user_id_to_notify:
                    await self._ws.broadcast_to_user(user_id_to_notify, payload)

            await self._bus.ack(STREAM_NOTIFY, "notification_worker", msg_id)
        except Exception as exc:
            logger.error("NotificationWorker: failed msg_id=%s: %s", msg_id, exc)


class AnalyticsWorker:
    """
    Consumes billing:usage_events → updates profit margin Redis counters.
    """

    def __init__(self, bus: BillingEventBus, redis):
        self._bus = bus
        self._redis = redis
        self._running = False

    async def start(self) -> None:
        self._running = True
        logger.info("AnalyticsWorker: started")
        while self._running:
            try:
                messages = await self._bus.read_usage_events(
                    "analytics_worker", CONSUMER_NAME,
                    count=POLL_COUNT, block_ms=POLL_BLOCK_MS,
                )
                for stream_name, entries in (messages or []):
                    for msg_id, fields in entries:
                        await self._process_analytics(msg_id, fields)
            except Exception as exc:
                logger.error("AnalyticsWorker: poll error: %s", exc)
                await asyncio.sleep(2)

    async def stop(self) -> None:
        self._running = False

    async def _process_analytics(self, msg_id: str, fields: dict) -> None:
        try:
            model       = fields.get(b"model", b"unknown").decode()
            cost_usd    = fields.get(b"estimated_cost_usd", b"0").decode()
            input_tok   = fields.get(b"input_tokens", b"0").decode()
            output_tok  = fields.get(b"output_tokens", b"0").decode()

            import time
            hour_key = f"analytics:cost:{model}:{int(time.time() // 3600)}"
            await self._redis.incrbyfloat(hour_key, float(cost_usd))
            await self._redis.expire(hour_key, 86400 * 7)

            tokens_key = f"analytics:tokens:{model}:{int(time.time() // 3600)}"
            await self._redis.incrby(tokens_key, int(input_tok) + int(output_tok))
            await self._redis.expire(tokens_key, 86400 * 7)

            await self._bus.ack(STREAM_USAGE, "analytics_worker", msg_id)
        except Exception as exc:
            logger.error("AnalyticsWorker: failed msg_id=%s: %s", msg_id, exc)


class ObservabilityWorker:
    """
    Consumes queue:observability.
    Records rolling error rates and latencies for AI providers in Redis via ProviderHealthTracker.
    """
    def __init__(self, bus: BillingEventBus, redis):
        self._bus = bus
        self._redis = redis
        self._running = False

    async def start(self) -> None:
        self._running = True
        logger.info("ObservabilityWorker: started")
        while self._running:
            try:
                messages = await self._bus.read_usage_events(
                    "observability_worker", CONSUMER_NAME,
                    count=POLL_COUNT, block_ms=POLL_BLOCK_MS,
                )
                for stream_name, entries in (messages or []):
                    for msg_id, fields in entries:
                        await self._process_observability(msg_id, fields)
            except Exception as exc:
                logger.error("ObservabilityWorker: poll error: %s", exc)
                await asyncio.sleep(2)

    async def stop(self) -> None:
        self._running = False

    async def _process_observability(self, msg_id: str, fields: dict) -> None:
        try:
            provider = fields.get(b"provider", b"").decode()
            model = fields.get(b"model", b"").decode()
            latency_ms = int(fields.get(b"latency_ms", b"0") or b"0")
            
            # Since this is a completed event, success = True
            success = True
            
            from services.provider_health import provider_health_tracker
            await provider_health_tracker.record_attempt(
                provider=provider,
                model=model,
                success=success,
                latency_ms=latency_ms,
            )
            
            await self._bus.ack(STREAM_USAGE, "observability_worker", msg_id)
        except Exception as exc:
            logger.error("ObservabilityWorker: failed msg_id=%s: %s", msg_id, exc)


class AsyncOptimizationWorker:
    """
    Consumes queue:async_optimization.
    Performs asynchronous prompt optimization and version logging/updates.
    """
    def __init__(self, bus: BillingEventBus, db_session_factory, redis):
        self._bus = bus
        self._db_factory = db_session_factory
        self._redis = redis
        self._running = False

    async def start(self) -> None:
        self._running = True
        logger.info("AsyncOptimizationWorker: started")
        while self._running:
            try:
                messages = await self._bus.read_usage_events(
                    "async_opt_worker", CONSUMER_NAME,
                    count=POLL_COUNT, block_ms=POLL_BLOCK_MS,
                )
                for stream_name, entries in (messages or []):
                    for msg_id, fields in entries:
                        await self._process_async_opt(msg_id, fields)
            except Exception as exc:
                logger.error("AsyncOptimizationWorker: poll error: %s", exc)
                await asyncio.sleep(2)

    async def stop(self) -> None:
        self._running = False

    async def _process_async_opt(self, msg_id: str, fields: dict) -> None:
        try:
            request_id = fields.get(b"request_id", b"").decode()
            user_id_str = fields.get(b"user_id", b"").decode()
            model = fields.get(b"model", b"").decode()
            provider = fields.get(b"provider", b"").decode()
            latency_ms = int(fields.get(b"latency_ms", b"0") or b"0")
            
            raw_in = fields.get(b"tokens_in") or fields.get(b"input_tokens") or b"0"
            input_tokens = int(raw_in)
            raw_out = fields.get(b"tokens_out") or fields.get(b"output_tokens") or b"0"
            output_tokens = int(raw_out)
            total_tokens = input_tokens + output_tokens

            org_id_raw = (fields.get(b"org_id") or b"").decode()
            org_id = int(org_id_raw) if org_id_raw else None

            async with self._db_factory() as db:
                from sqlalchemy import select
                from database.models import PromptAnalysis, PromptVersion
                
                user_id = int(user_id_str) if user_id_str.isdigit() else None
                
                analysis = None
                if user_id:
                    stmt = select(PromptAnalysis).where(
                        PromptAnalysis.user_id == user_id,
                        PromptAnalysis.model_name == model
                    ).order_by(PromptAnalysis.created_at.desc()).limit(1)
                    res = await db.execute(stmt)
                    analysis = res.scalars().first()
                
                if analysis:
                    from services.tenant_crypto import get_or_create_user_dek, decrypt_payload
                    user_dek = None
                    try:
                        from database.models import User
                        user_obj = await db.get(User, user_id)
                        if user_obj:
                            user_dek = await get_or_create_user_dek(user_obj, db)
                    except Exception:
                        pass
                    
                    raw_prompt = analysis.raw_prompt
                    best_prompt = analysis.best_prompt
                    if user_dek:
                        try:
                            raw_prompt = decrypt_payload(raw_prompt, user_dek)
                            best_prompt = decrypt_payload(best_prompt, user_dek)
                        except Exception:
                            pass
                    
                    from services.versioning_service import get_versioning_service
                    vs = get_versioning_service()
                    config = {
                        "model_name": model,
                        "model_provider": provider,
                        "temperature": 0.2,
                    }
                    v_hash = vs.generate_fingerprint(raw_prompt, config)
                    
                    stmt_v = select(PromptVersion).where(PromptVersion.version_hash == v_hash)
                    res_v = await db.execute(stmt_v)
                    existing_version = res_v.scalars().first()
                    
                    if existing_version:
                        existing_version.latency_ms = latency_ms
                        existing_version.total_tokens = total_tokens
                        db.add(existing_version)
                    else:
                        new_version = PromptVersion(
                            version_hash=v_hash,
                            raw_prompt=raw_prompt,
                            config_snapshot=config,
                            best_prompt=best_prompt,
                            result_snapshot={"cost_estimate": {"total_tokens": total_tokens}},
                            model_name=model,
                            provider=provider,
                            latency_ms=latency_ms,
                            total_tokens=total_tokens,
                            org_id=org_id
                        )
                        db.add(new_version)
                    await db.commit()
                    logger.info("AsyncOptimizationWorker: saved/updated PromptVersion %s", v_hash[:8])
            
            await self._bus.ack(STREAM_USAGE, "async_opt_worker", msg_id)
        except Exception as exc:
            logger.error("AsyncOptimizationWorker: failed msg_id=%s: %s", msg_id, exc)


async def start_all_workers(bus: BillingEventBus, db_session_factory,
                             redis, websocket_manager=None) -> None:
    """Launch all billing workers as background tasks."""
    billing      = BillingWorker(bus, db_session_factory, redis)
    notify       = NotificationWorker(bus, websocket_manager)
    analytics    = AnalyticsWorker(bus, redis)
    observability = ObservabilityWorker(bus, redis)
    async_opt    = AsyncOptimizationWorker(bus, db_session_factory, redis)

    logger.info("Starting all billing workers...")
    await asyncio.gather(
        billing.start(),
        notify.start(),
        analytics.start(),
        observability.start(),
        async_opt.start(),
        return_exceptions=True,
    )
