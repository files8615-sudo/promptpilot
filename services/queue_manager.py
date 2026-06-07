"""
services/queue_manager.py
-------------------------
Production-grade backpressure queue manager for the Prompt Intelligence Engine.

Flow:
  - Tracks active concurrent request count in Redis.
  - If count >= MAX_CONCURRENT: enqueues request body + metadata, returns 202 Accepted.
  - If capacity available: processes inline immediately.
  - Background async worker continuously drains the queue.

Redis keys:
  queue:prompt_jobs         -> FIFO list of serialized job payloads
  queue:active_count        -> atomic counter of in-flight requests
  queue:metrics             -> hash of queue stats (enqueued, processed, errors)
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from dataclasses import asdict, dataclass
from typing import Any, Callable, Coroutine, Dict, Optional
from observability.sdk import get_tracer
from services.tenancy import namespaced_key, safe_tenant_label
from observability.instruments import record_dlq_event

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
MAX_CONCURRENT_REQUESTS: int = int(os.getenv("QUEUE_MAX_CONCURRENT", "50"))
QUEUE_KEY = "queue:prompt_jobs"
ACTIVE_COUNT_KEY = "queue:active_count"
METRICS_KEY = "queue:metrics"
JOB_TTL_SECONDS: int = int(os.getenv("QUEUE_JOB_TTL_SECONDS", "300"))  # 5 min
WORKER_POLL_INTERVAL: float = float(os.getenv("QUEUE_WORKER_POLL_INTERVAL", "0.1"))
WORKER_JOB_TIMEOUT: float = float(os.getenv("QUEUE_JOB_TIMEOUT_SECONDS", "60.0"))
# DLQ + retry governance
MAX_RETRIES: int = int(os.getenv("QUEUE_MAX_RETRIES", "5"))
DLQ_KEY = "queue:dlq:prompt_jobs"
POISON_THRESHOLD: int = int(os.getenv("QUEUE_POISON_THRESHOLD", "3"))

# Partitioning to reduce Redis contention
PARTITION_COUNT: int = int(os.getenv("QUEUE_PARTITION_COUNT", "4"))
QUEUE_KEY_PREFIX = "queue:prompt_jobs:part"

# Per-tenant concurrency cap (adaptive throttling)
TENANT_MAX_CONCURRENCY_DEFAULT: int = int(os.getenv("TENANT_MAX_CONCURRENCY", "10"))

# Worker heartbeat TTL (seconds)
WORKER_HEARTBEAT_TTL: int = int(os.getenv("WORKER_HEARTBEAT_TTL", "15"))

# Backpressure configuration
BACKPRESSURE_HIGH_WATERMARK: int = int(os.getenv("BACKPRESSURE_HIGH_WATERMARK", "200"))
BACKPRESSURE_LOW_WATERMARK: int = int(os.getenv("BACKPRESSURE_LOW_WATERMARK", "50"))
BACKPRESSURE_KEY: str = "backpressure:global"
BACKPRESSURE_TTL: int = int(os.getenv("BACKPRESSURE_TTL_SECONDS", "10"))

# Delayed requeue (ZSET) for exponential backoff
DELAYED_ZSET: str = os.getenv("DELAYED_ZSET", "queue:delayed:prompt_jobs")
BACKOFF_BASE_SECONDS: int = int(os.getenv("BACKOFF_BASE_SECONDS", "2"))
BACKOFF_MAX_SECONDS: int = int(os.getenv("BACKOFF_MAX_SECONDS", "300"))
ZSET_POLL_INTERVAL: float = float(os.getenv("ZSET_POLL_INTERVAL", "1.0"))
ZSET_BATCH_SIZE: int = int(os.getenv("ZSET_BATCH_SIZE", "50"))


@dataclass
class QueuedJob:
    job_id: str
    tenant_id: str
    payload: Dict[str, Any]          # Serialized PromptRequest
    enqueued_at: float
    retry_count: int = 0
    trace_id: Optional[str] = None
    parent_id: Optional[str] = None
    priority: int = 0                 # Higher = higher priority (future use)
    partition: int = 0


# ---------------------------------------------------------------------------
# Redis helpers
# ---------------------------------------------------------------------------
def _get_redis():
    try:
        from shared_state import get_redis_client
        return get_redis_client()
    except Exception:
        return None


async def _redis_incr(redis, key: str) -> Optional[int]:
    try:
        return await asyncio.wait_for(redis.incr(key), timeout=0.5)
    except Exception as e:
        logger.warning("queue_manager: INCR failed: %s", e)
        return None


async def _redis_decr(redis, key: str) -> None:
    try:
        count = await asyncio.wait_for(redis.decr(key), timeout=0.5)
        # Guard against negative counts from crashes
        if count is not None and int(count) < 0:
            await asyncio.wait_for(redis.set(key, 0), timeout=0.5)
    except Exception as e:
        logger.warning("queue_manager: DECR failed: %s", e)


async def _redis_get_int(redis, key: str) -> int:
    try:
        val = await asyncio.wait_for(redis.get(key), timeout=0.5)
        return int(val) if val else 0
    except Exception:
        return 0


async def _redis_lpush(redis, key: str, value: str) -> Optional[int]:
    try:
        result = await asyncio.wait_for(redis.lpush(key, value), timeout=0.5)
        return int(result) if result else None
    except Exception as e:
        logger.warning("queue_manager: LPUSH failed: %s", e)
        return None


async def _redis_brpop(redis, key: str | list, timeout: float = 1.0) -> Optional[tuple]:
    try:
        if isinstance(key, list):
            return await asyncio.wait_for(redis.brpop(key, timeout=timeout), timeout=timeout + 0.5)
        return await asyncio.wait_for(redis.brpop([key], timeout=timeout), timeout=timeout + 0.5)
    except asyncio.TimeoutError:
        return None
    except Exception as e:
        logger.warning("queue_manager: BRPOP failed: %s", e)
        return None


async def _redis_llen(redis, key: str) -> int:
    try:
        result = await asyncio.wait_for(redis.llen(key), timeout=0.5)
        return int(result) if result else 0
    except Exception:
        return 0


def _choose_partition(tenant_id: str) -> int:
    try:
        return hash(tenant_id) % max(1, PARTITION_COUNT)
    except Exception:
        return 0


async def _redis_hincrby(redis, key: str, field: str, amount: int = 1) -> None:
    try:
        await asyncio.wait_for(redis.hincrby(key, field, amount), timeout=0.5)
    except Exception:
        pass


async def _redis_hset(redis, key: str, field: str, value) -> None:
    try:
        await asyncio.wait_for(redis.hset(key, field, value), timeout=0.5)
    except Exception:
        pass


async def _redis_get(redis, key: str):
    try:
        return await asyncio.wait_for(redis.get(key), timeout=0.5)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# QueueManager
# ---------------------------------------------------------------------------
class QueueManager:
    """
    Manages backpressure for the Prompt Intelligence Engine.

    Usage:
        qm = QueueManager()
        result = await qm.submit(request_payload, tenant_id, process_fn)
        if result["queued"]:
            # Return HTTP 202 with job_id
        else:
            # Return HTTP 200 with result["output"]
    """

    def __init__(self):
        self._worker_task: Optional[asyncio.Task] = None
        self._shutdown = False
        # In-memory fallback queue when Redis is unavailable
        self._local_queue: asyncio.Queue = asyncio.Queue(maxsize=500)
        self._local_active: int = 0
        self._local_lock = asyncio.Lock()
        # Registry of pending futures for job completion notification
        self._pending_jobs: Dict[str, asyncio.Future] = {}
        self._process_fn: Optional[Callable[..., Coroutine]] = None

    def set_process_fn(self, fn: Callable[..., Coroutine]) -> None:
        """Register the async callable that processes a job payload."""
        self._process_fn = fn

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    async def submit(
        self,
        payload: Dict[str, Any],
        tenant_id: str = "global",
        process_fn: Optional[Callable[..., Coroutine]] = None,
    ) -> Dict[str, Any]:
        """
        Submit a job for processing.

        Returns:
            {"queued": False, "output": <result>}   -- processed inline
            {"queued": True,  "job_id": <id>}        -- enqueued (202)
        """
        fn = process_fn or self._process_fn
        if fn is None:
            raise RuntimeError("QueueManager.submit: no process_fn registered")

        redis = _get_redis()
        active = await self._get_active_count(redis)
        # Per-tenant adaptive throttling: if tenant is already at per-tenant cap, enqueue
        tenant_cap = TENANT_MAX_CONCURRENCY_DEFAULT
        try:
            # read per-tenant cap from Redis config if present
            if redis:
                tcap = await asyncio.wait_for(redis.get(f"tenant:cap:{tenant_id}"), timeout=0.5)
                if tcap:
                    tenant_cap = int(tcap)
        except Exception:
            pass

        # If global backpressure is active, prefer enqueue path and surface retry-after
        bp_active = False
        try:
            if redis:
                bp_val = await _redis_get(redis, BACKPRESSURE_KEY)
                bp_active = bool(bp_val)
        except Exception:
            bp_active = False

        if bp_active and active >= MAX_CONCURRENT_REQUESTS:
            # Immediate backpressure signal: synthesize job id but indicate backpressure
            job_id = uuid.uuid4().hex
            retry_after = int(os.getenv("BACKPRESSURE_RETRY_AFTER", "5"))
            return {"queued": True, "job_id": job_id, "backpressure": True, "retry_after": retry_after}

        if active < MAX_CONCURRENT_REQUESTS and active < tenant_cap:
            # Process inline
            await self._increment_active(redis)
            try:
                tracer = get_tracer()
                with tracer.start_as_current_span("queue.process.inline") as span:
                    span.set_attribute("tenant.id", tenant_id)
                    span.set_attribute("queue.inline", True)
                    span.set_attribute("trace.id", payload.get("trace_id") or payload.get("traceId") or "" )
                    result = await asyncio.wait_for(fn(payload), timeout=WORKER_JOB_TIMEOUT)
                await _redis_hincrby(redis, METRICS_KEY, "processed") if redis else None
                return {"queued": False, "output": result}
            except asyncio.TimeoutError:
                logger.error(
                    "queue_manager: inline job timed out after %.1fs. tenant=%s",
                    WORKER_JOB_TIMEOUT, tenant_id,
                )
                await _redis_hincrby(redis, METRICS_KEY, "timeouts") if redis else None
                raise
            except Exception as exc:
                await _redis_hincrby(redis, METRICS_KEY, "errors") if redis else None
                raise
            finally:
                await self._decrement_active(redis)
        else:
            # Backpressure: enqueue
            job_id = uuid.uuid4().hex
            job = QueuedJob(
                job_id=job_id,
                tenant_id=tenant_id,
                payload=payload,
                enqueued_at=time.time(),
            )
            # capture or synthesize trace id for execution lineage
            try:
                job.trace_id = payload.get("trace_id") or payload.get("traceId") or uuid.uuid4().hex
            except Exception:
                job.trace_id = uuid.uuid4().hex
            # select partition to reduce contention
            job.partition = _choose_partition(tenant_id)
            # trace enqueue
            tracer = get_tracer()
            with tracer.start_as_current_span("queue.enqueue") as span:
                span.set_attribute("job.id", job_id)
                span.set_attribute("tenant.id", tenant_id)
                span.set_attribute("queue.partition", job.partition)
                span.set_attribute("trace.id", job.trace_id or "")
                await self._enqueue(redis, job)
                # record active tenant for worker discovery
                try:
                    await asyncio.wait_for(redis.sadd("tenants:active", job.tenant_id), timeout=0.5)
                except Exception:
                    pass
            logger.info(
                "queue_manager: backpressure triggered. active=%d max=%d job_id=%s tenant=%s",
                active, MAX_CONCURRENT_REQUESTS, job_id[:8], tenant_id,
            )
            await _redis_hincrby(redis, METRICS_KEY, "enqueued") if redis else None
            # per-partition metric
            if redis:
                try:
                    await asyncio.wait_for(redis.hincrby(METRICS_KEY, f"enqueued_part_{job.partition}", 1), timeout=0.5)
                except Exception:
                    pass
            return {"queued": True, "job_id": job_id}

    async def get_queue_depth(self) -> int:
        redis = _get_redis()
        if redis:
            # sum depths across partitions for accurate depth
            total = 0
            try:
                tenants = await asyncio.wait_for(redis.smembers("tenants:active"), timeout=0.5) or []
                if tenants:
                    for t in tenants:
                        tstr = t.decode() if isinstance(t, bytes) else t
                        for p in range(max(1, PARTITION_COUNT)):
                            key = namespaced_key(tstr, f"{QUEUE_KEY_PREFIX}{p}")
                            total += await _redis_llen(redis, key)
                else:
                    for p in range(max(1, PARTITION_COUNT)):
                        key = f"{QUEUE_KEY_PREFIX}{p}"
                        total += await _redis_llen(redis, key)
            except Exception:
                return await _redis_llen(redis, QUEUE_KEY)
            return total
        return self._local_queue.qsize()

    async def get_active_count(self) -> int:
        redis = _get_redis()
        return await self._get_active_count(redis)

    async def get_metrics(self) -> Dict[str, Any]:
        redis = _get_redis()
        depth = await self.get_queue_depth()
        active = await self.get_active_count()
        raw_metrics: Dict[str, int] = {}
        if redis:
            try:
                raw = await asyncio.wait_for(redis.hgetall(METRICS_KEY), timeout=0.5)
                raw_metrics = {k.decode() if isinstance(k, bytes) else k: int(v) for k, v in (raw or {}).items()}
            except Exception:
                pass
        return {
            "queue_depth": depth,
            "active_requests": active,
            "max_concurrent": MAX_CONCURRENT_REQUESTS,
            **raw_metrics,
        }

    # ------------------------------------------------------------------
    # Background Worker
    # ------------------------------------------------------------------
    def start_worker(self) -> None:
        """Start the background queue drain worker. Call once at app startup."""
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(self._worker_loop(), name="queue-drain-worker")
            # start heartbeat registrar
            self._worker_id = uuid.uuid4().hex
            self._heartbeat_task = asyncio.create_task(self._worker_heartbeat_loop(), name="queue-worker-heartbeat")
            # start delayed requeue scheduler (handles exponential backoff)
            self._delayed_task = asyncio.create_task(self._delayed_requeue_loop(), name="queue-delayed-requeue")
            logger.info("queue_manager: background worker started")

    def stop_worker(self) -> None:
        """Signal the worker to shut down gracefully."""
        self._shutdown = True
        if self._worker_task and not self._worker_task.done():
            self._worker_task.cancel()
            logger.info("queue_manager: background worker stop requested")
        # cancel heartbeat
        try:
            if hasattr(self, "_heartbeat_task") and self._heartbeat_task and not self._heartbeat_task.done():
                self._heartbeat_task.cancel()
        except Exception:
            pass
        try:
            if hasattr(self, "_delayed_task") and self._delayed_task and not self._delayed_task.done():
                self._delayed_task.cancel()
        except Exception:
            pass

    async def _worker_loop(self) -> None:
        """Continuously pop jobs from Redis queue and process them."""
        logger.info("queue_manager: worker loop running. poll_interval=%.2fs", WORKER_POLL_INTERVAL)
        while not self._shutdown:
            try:
                await self._drain_one_job()
                # periodically evaluate backpressure based on queue depth
                try:
                    redis = _get_redis()
                    if redis:
                        depth = await self.get_queue_depth()
                        if depth >= BACKPRESSURE_HIGH_WATERMARK:
                            try:
                                await asyncio.wait_for(redis.setex(BACKPRESSURE_KEY, BACKPRESSURE_TTL, "1"), timeout=0.5)
                                await _redis_hset(redis, METRICS_KEY, "backpressure_active", 1)
                            except Exception:
                                pass
                        elif depth <= BACKPRESSURE_LOW_WATERMARK:
                            try:
                                await asyncio.wait_for(redis.delete(BACKPRESSURE_KEY), timeout=0.5)
                                await _redis_hset(redis, METRICS_KEY, "backpressure_active", 0)
                            except Exception:
                                pass
                except Exception:
                    pass
            except asyncio.CancelledError:
                logger.info("queue_manager: worker cancelled")
                break
            except Exception as exc:
                logger.error("queue_manager: worker loop error: %s", exc, exc_info=True)
                await asyncio.sleep(1.0)  # Back off on unexpected errors
            await asyncio.sleep(WORKER_POLL_INTERVAL)

    async def _drain_one_job(self) -> None:
        if self._process_fn is None:
            return

        redis = _get_redis()
        active = await self._get_active_count(redis)
        if active >= MAX_CONCURRENT_REQUESTS:
            return  # Still overloaded; wait

        job_raw = await self._dequeue(redis)
        if job_raw is None:
            return

        try:
            job_data = json.loads(job_raw)
            job = QueuedJob(**job_data)
        except Exception as exc:
            logger.error("queue_manager: failed to deserialize job: %s", exc)
            return

        # Discard expired jobs
        age = time.time() - job.enqueued_at
        if age > JOB_TTL_SECONDS:
            logger.warning(
                "queue_manager: discarding expired job. job_id=%s age=%.1fs",
                job.job_id[:8], age,
            )
            await _redis_hincrby(redis, METRICS_KEY, "expired") if redis else None
            return

        await self._increment_active(redis)
        try:
            logger.info(
                "queue_manager: processing queued job. job_id=%s age=%.1fs tenant=%s",
                job.job_id[:8], age, job.tenant_id,
            )
            tracer = get_tracer()
            with tracer.start_as_current_span("queue.process.queued") as span:
                span.set_attribute("job.id", job.job_id)
                span.set_attribute("tenant.id", job.tenant_id)
                span.set_attribute("retry.count", int(job.retry_count or 0))
                span.set_attribute("trace.id", job.trace_id or "")
                result = await asyncio.wait_for(self._process_fn(job.payload), timeout=WORKER_JOB_TIMEOUT)
            await _redis_hincrby(redis, METRICS_KEY, "processed") if redis else None

            # Notify any waiting futures
            fut = self._pending_jobs.pop(job.job_id, None)
            if fut and not fut.done():
                fut.set_result(result)

        except asyncio.TimeoutError:
            logger.error("queue_manager: queued job timed out. job_id=%s", job.job_id[:8])
            await _redis_hincrby(redis, METRICS_KEY, "timeouts") if redis else None
            fut = self._pending_jobs.pop(job.job_id, None)
            if fut and not fut.done():
                fut.set_exception(TimeoutError(f"Job {job.job_id} timed out"))
        except Exception as exc:
            logger.error("queue_manager: queued job failed. job_id=%s error=%s", job.job_id[:8], exc)
            await _redis_hincrby(redis, METRICS_KEY, "errors") if redis else None
            # Retry governance: increment retry_count and requeue or send to DLQ
            try:
                job.retry_count = (job.retry_count or 0) + 1
                if job.retry_count > MAX_RETRIES:
                    # move to DLQ
                    logger.warning("queue_manager: moving job to DLQ. job_id=%s retries=%d", job.job_id[:8], job.retry_count)
                    if redis:
                        await _redis_lpush(redis, namespaced_key(job.tenant_id, DLQ_KEY), json.dumps(asdict(job)))
                        # record DLQ event for analytics
                        try:
                            record_dlq_event(DLQ_KEY, "max_retries")
                        except Exception:
                            pass
                        # increment tenant poison counter
                        try:
                            pcount = await asyncio.wait_for(redis.incr(namespaced_key(job.tenant_id, f"poison:tenant:{job.tenant_id}")), timeout=0.5)
                            # set TTL for poison counter to keep temporary
                            await asyncio.wait_for(redis.expire(namespaced_key(job.tenant_id, f"poison:tenant:{job.tenant_id}"), 24*3600), timeout=0.5)
                            if pcount and int(pcount) >= POISON_THRESHOLD:
                                await asyncio.wait_for(redis.setex(namespaced_key(job.tenant_id, f"tenant:poisoned:{job.tenant_id}"), 24*3600, "1"), timeout=0.5)
                                logger.warning("queue_manager: tenant %s marked as poisoned (pcount=%s)", job.tenant_id, pcount)
                        except Exception:
                            pass
                    fut = self._pending_jobs.pop(job.job_id, None)
                    if fut and not fut.done():
                        fut.set_exception(RuntimeError("Job moved to DLQ"))
                else:
                    # exponential backoff before requeueing: schedule into ZSET with score=available_at
                    job.retry_count = int(job.retry_count)
                    delay = min(BACKOFF_MAX_SECONDS, BACKOFF_BASE_SECONDS * (2 ** (job.retry_count - 1)))
                    job.enqueued_at = time.time() + delay
                    serialized = json.dumps(asdict(job))
                    if redis:
                        try:
                            # zadd mapping: member -> score
                            await asyncio.wait_for(redis.zadd(DELAYED_ZSET, {serialized: job.enqueued_at}), timeout=0.5)
                            await _redis_hincrby(redis, METRICS_KEY, "delayed_requeued")
                        except Exception:
                            # fallback to immediate list push
                            await _redis_lpush(redis, f"{QUEUE_KEY_PREFIX}{job.partition}", serialized)
                    else:
                        # schedule into local queue after delay
                        async def _delayed_put(val, dly):
                            await asyncio.sleep(dly)
                            try:
                                self._local_queue.put_nowait(val)
                            except asyncio.QueueFull:
                                logger.error("queue_manager: local queue full on retry; dropping job %s", job.job_id[:8])

                        asyncio.create_task(_delayed_put(serialized, delay))

                    fut = self._pending_jobs.pop(job.job_id, None)
                    if fut and not fut.done():
                        fut.set_exception(exc)
            except Exception as e2:
                logger.exception("queue_manager: error while handling retry logic: %s", e2)
        finally:
            await self._decrement_active(redis)

    # ------------------------------------------------------------------
    # Redis / local queue helpers
    # ------------------------------------------------------------------
    async def _get_active_count(self, redis) -> int:
        if redis:
            return await _redis_get_int(redis, ACTIVE_COUNT_KEY)
        async with self._local_lock:
            return self._local_active

    async def _increment_active(self, redis) -> None:
        if redis:
            await _redis_incr(redis, ACTIVE_COUNT_KEY)
        else:
            async with self._local_lock:
                self._local_active += 1

    async def _decrement_active(self, redis) -> None:
        if redis:
            await _redis_decr(redis, ACTIVE_COUNT_KEY)
        else:
            async with self._local_lock:
                self._local_active = max(0, self._local_active - 1)

    async def _enqueue(self, redis, job: QueuedJob) -> None:
        serialized = json.dumps(asdict(job))
        if redis:
            # push to partition-specific list to reduce contention
            partition_key = namespaced_key(job.tenant_id, f"{QUEUE_KEY_PREFIX}{job.partition}")
            try:
                await _redis_lpush(redis, partition_key, serialized)
            except Exception:
                # fallback to global tenant-scoped key
                await _redis_lpush(redis, namespaced_key(job.tenant_id, QUEUE_KEY), serialized)
        else:
            try:
                self._local_queue.put_nowait(serialized)
            except asyncio.QueueFull:
                logger.error("queue_manager: local queue full! dropping job %s", job.job_id[:8])

    async def _dequeue(self, redis) -> Optional[str]:
        if redis:
            # wait on all partition keys across active tenants to reduce single-key contention
            tenants = []
            try:
                tenants = await asyncio.wait_for(redis.smembers("tenants:active"), timeout=0.5) or []
            except Exception:
                tenants = []
            keys = []
            if tenants:
                for t in tenants:
                    tstr = t.decode() if isinstance(t, bytes) else t
                    for p in range(max(1, PARTITION_COUNT)):
                        keys.append(namespaced_key(tstr, f"{QUEUE_KEY_PREFIX}{p}"))
            else:
                keys = [f"{QUEUE_KEY_PREFIX}{p}" for p in range(max(1, PARTITION_COUNT))]
            try:
                result = await _redis_brpop(redis, keys, timeout=WORKER_POLL_INTERVAL)
                # Note: _redis_brpop wrapper expects a single key; call underlying client directly for multiple keys if available
                # Fallback: iterate partitions and try non-blocking pop
                if result:
                    _, value = result
                    return value.decode() if isinstance(value, bytes) else value
                # fallback: poll keys non-blocking
                for k in keys:
                    try:
                        val = await asyncio.wait_for(redis.rpop(k), timeout=0.1)
                        if val:
                            return val.decode() if isinstance(val, bytes) else val
                    except Exception:
                        continue
            except Exception:
                # fall back to single-key brpop
                result = await _redis_brpop(redis, QUEUE_KEY, timeout=WORKER_POLL_INTERVAL)
                if result:
                    _, value = result
                    return value.decode() if isinstance(value, bytes) else value
            return None
        try:
            return self._local_queue.get_nowait()
        except asyncio.QueueEmpty:
            return None

    async def _worker_heartbeat_loop(self) -> None:
        """Register a heartbeat key for autoscaling and discovery."""
        redis = _get_redis()
        if not redis:
            return
        wid = getattr(self, "_worker_id", uuid.uuid4().hex)
        key = f"workers:{wid}"
        while not self._shutdown:
            try:
                await asyncio.wait_for(redis.setex(key, WORKER_HEARTBEAT_TTL, "1"), timeout=0.5)
            except Exception:
                pass
            await asyncio.sleep(max(1, WORKER_HEARTBEAT_TTL // 2))

    async def _delayed_requeue_loop(self) -> None:
        """Move due items from the delayed ZSET back to partition lists when their score <= now."""
        redis = _get_redis()
        if not redis:
            return
        # attempt to load atomic Lua script (lazy-load to avoid startup ordering issues)
        if not getattr(self, "_atomic_requeue_sha", None):
            try:
                script_path = os.path.join(os.path.dirname(__file__), "redis_scripts", "atomic_requeue.lua")
                with open(script_path, "r", encoding="utf-8") as fh:
                    script_src = fh.read()
                try:
                    sha = await asyncio.wait_for(redis.script_load(script_src), timeout=1.0)
                    self._atomic_requeue_sha = sha
                    logger.info("queue_manager: loaded atomic requeue Lua script sha=%s", sha)
                except Exception:
                    self._atomic_requeue_sha = None
            except Exception:
                self._atomic_requeue_sha = None
        while not self._shutdown:
            try:
                now = time.time()
                # get a batch of due items
                try:
                    items = await asyncio.wait_for(redis.zrangebyscore(DELAYED_ZSET, min='-inf', max=now, start=0, num=ZSET_BATCH_SIZE), timeout=1.0)
                except TypeError:
                    # older clients may use different arg order
                    try:
                        items = await asyncio.wait_for(redis.zrangebyscore(DELAYED_ZSET, '-inf', now, 0, ZSET_BATCH_SIZE), timeout=1.0)
                    except Exception:
                        items = []
                except Exception:
                    items = []

                if not items:
                    await asyncio.sleep(ZSET_POLL_INTERVAL)
                    continue

                for member in items:
                    try:
                        val = member.decode() if isinstance(member, bytes) else member
                        try:
                            j = json.loads(val)
                            p = int(j.get('partition', 0))
                        except Exception:
                            p = 0

                        # Try atomic Lua move: zrem then lpush in one script
                        sha = getattr(self, "_atomic_requeue_sha", None)
                        if sha:
                            try:
                                # EVALSHA sha numkeys key1 key2 arg1
                                moved = await asyncio.wait_for(redis.evalsha(sha, 2, DELAYED_ZSET, f"{QUEUE_KEY_PREFIX}{p}", val), timeout=1.0)
                                if moved:
                                    continue
                            except Exception:
                                # fall back to non-atomic path
                                pass

                        # fallback: remove then push (non-atomic)
                        removed = await redis.zrem(DELAYED_ZSET, member)
                        if not removed:
                            continue
                        # push back to the tenant-scoped partition list
                        tenant_id = j.get('tenant_id') if isinstance(j, dict) else None
                        await _redis_lpush(redis, namespaced_key(tenant_id, f"{QUEUE_KEY_PREFIX}{p}"), val)
                    except Exception:
                        logger.exception('queue_manager: failed moving delayed item back to queue')
                # tiny sleep to yield
                await asyncio.sleep(0)
            except asyncio.CancelledError:
                break
            except Exception:
                await asyncio.sleep(ZSET_POLL_INTERVAL)


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------
_queue_manager_instance: Optional[QueueManager] = None


def get_queue_manager() -> QueueManager:
    global _queue_manager_instance
    if _queue_manager_instance is None:
        _queue_manager_instance = QueueManager()
    return _queue_manager_instance
