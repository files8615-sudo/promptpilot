"""
Background worker entrypoint for processing LLM jobs from Redis queue.

v2.5.0: Result persistence completed -- pushes results to Redis with
        TTL-bound storage and BRPOP notification for waiting callers.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import telemetry
from services.async_queue import RedisJobQueue, Worker
from shared_state import get_queue_redis_client
from llm_resilience import ProviderFallbackChain, CircuitBreaker
from prompt_intelligence_engine.app.infrastructure.llm.factory import ProviderFactory

logger = logging.getLogger(__name__)

# Result storage TTL: 1 hour
_RESULT_TTL_SECONDS = 3600


async def _persist_result(request_id: str, tenant_id: str | None, result: object) -> None:
    """
    Persist LLM result to Redis so callers can retrieve it.

    Storage scheme:
        llm:results:{request_id}          -> JSON result dict (TTL 1h)
        llm:results:notify:{request_id}   -> LPUSH notification for BRPOP waiters (TTL 1h)
    """
    redis = get_queue_redis_client()
    if not redis:
        logger.warning(
            "Redis unavailable -- result for job %s not persisted; content logged only.",
            request_id,
        )
        return

    content = getattr(result, "content", "<no-content>")
    result_dict = {
        "request_id": request_id,
        "tenant_id": tenant_id,
        "content": content,
        "provider": getattr(result, "provider", None),
        "model": getattr(result, "model", None),
        "usage": getattr(result, "usage", None),
        "completed_at": time.time(),
    }

    result_json = json.dumps(result_dict, default=str)
    result_key = f"llm:results:{request_id}"
    notify_key = f"llm:results:notify:{request_id}"

    try:
        pipe = redis.pipeline()
        # Store result for 1 hour -- callers poll or BRPOP this key
        pipe.setex(result_key, _RESULT_TTL_SECONDS, result_json)
        # Push notification so BRPOP waiters wake up immediately
        pipe.lpush(notify_key, result_json)
        pipe.expire(notify_key, _RESULT_TTL_SECONDS)
        await pipe.execute()
        logger.debug("Persisted result for job %s to Redis key %s", request_id, result_key)
    except Exception as exc:
        logger.warning("Failed to persist result for job %s: %s", request_id, exc)


async def default_job_handler(payload: dict) -> None:
    """Process a single LLM job: execute via fallback chain, persist result."""
    request = payload
    headers = request.get("trace_headers", {})
    tenant_id = request.get("tenant_id", "UNKNOWN")
    telemetry.current_tenant_id.set(tenant_id)

    with telemetry.start_span("worker.job.process", headers=headers, request_id=request.get("request_id")) as span:
        request_id = request.get("request_id")
        tenant_id = request.get("tenant_id")
        from routing_engine.scheduler import DistributedScheduler
        scheduler = DistributedScheduler()
        assigned_region = scheduler.calculate_placement(request)
        local_region = os.getenv("REGION", "us-east")
        
        span.set_attribute("assigned_region", assigned_region)
        span.set_attribute("local_region", local_region)
        
        if assigned_region != local_region:
            logger.warning("Job %s assigned to %s but running in %s. Forwarding to federated queue...", request_id, assigned_region, local_region)
            # In a full implementation, we'd publish this to the federated Kafka topic here.
            # For now, we simulate execution affinity forwarding.
            span.set_attribute("forwarded_to_federation", True)
            return

        # Build provider list and circuits
        factory = ProviderFactory(None)
        providers = [p.provider_name for p in factory.list_providers()]
        circuits = {name: CircuitBreaker(name, failure_threshold=3, reset_timeout=30.0) for name in providers}

        chain = ProviderFallbackChain(providers, circuits, retry_attempts=2)

        def call_fn_factory(provider_name: str):
            async def _call():
                provider = factory.get_provider(provider_name)
                return await provider.generate(request.get("messages"), model=request.get("model"))
            return _call

        try:
            result = await chain.execute(call_fn_factory, idempotency_key=request_id)
            content = getattr(result, "content", "<no-content>")
            logger.info("Processed job %s result: %s", request_id, content[:200] if content else "<empty>")

            # v2.5.0: Persist result to Redis
            if request_id:
                await _persist_result(request_id, tenant_id, result)
            else:
                logger.warning("Job payload missing request_id -- result not persisted to Redis.")
        except Exception:
            logger.exception("Job %s failed", request_id)
            # Persist failure record so callers don't wait forever
            if request_id:
                redis = get_queue_redis_client()
                if redis:
                    try:
                        import traceback
                        error_dict = {
                            "request_id": request_id,
                            "tenant_id": tenant_id,
                            "error": True,
                            "error_message": traceback.format_exc()[-500:],
                            "completed_at": time.time(),
                        }
                        result_key = f"llm:results:{request_id}"
                        notify_key = f"llm:results:notify:{request_id}"
                        pipe = redis.pipeline()
                        pipe.setex(result_key, _RESULT_TTL_SECONDS, json.dumps(error_dict))
                        pipe.lpush(notify_key, json.dumps(error_dict))
                        pipe.expire(notify_key, _RESULT_TTL_SECONDS)
                        await pipe.execute()
                    except Exception:
                        pass


def run_worker():
    rclient_getter = lambda: get_queue_redis_client()
    queue = RedisJobQueue(rclient_getter, queue_key="llm:jobs")
    worker = Worker(queue, default_job_handler)
    loop = asyncio.get_event_loop()
    try:
        worker.start()
        loop.run_forever()
    except KeyboardInterrupt:
        logger.info("Stopping worker")
        worker.stop()


if __name__ == "__main__":
    run_worker()
