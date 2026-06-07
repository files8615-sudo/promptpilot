import asyncio
import json

import pytest

from services.queue_client import dead_letter_queue_key, inflight_lease_key
from workers import arq_worker


@pytest.mark.asyncio
async def test_recover_expired_inflight_requeues_job(queue_test_doubles):
    queue_client = queue_test_doubles["queue_client"]
    redis = queue_test_doubles["redis"]

    queue_key = "v2:queue:fast:q:0"
    payload = {"job_id": "lease-expired-1", "request": {"raw_prompt": "hello"}}
    await queue_client.push(queue_key, json.dumps(payload))

    reserved = await queue_client.reserve([queue_key], timeout=0)
    assert reserved is not None
    _, _raw, lease_token = reserved

    await redis.delete(inflight_lease_key(queue_key, lease_token))

    recovered = await queue_client.recover_expired_inflight([queue_key])
    assert recovered == 1

    reserved_again = await queue_client.reserve([queue_key], timeout=0)
    assert reserved_again is not None
    _, raw_again, lease_token_again = reserved_again
    assert json.loads(raw_again)["job_id"] == "lease-expired-1"
    assert await queue_client.ack(queue_key, lease_token_again) is True


@pytest.mark.asyncio
async def test_worker_requeues_retryable_failure_before_dlq(queue_test_doubles, monkeypatch):
    queue_client = queue_test_doubles["queue_client"]
    queue_key = "v2:queue:fast:q:1"

    async def _retryable_failure(_payload):
        return {"success": False, "retryable": True, "error": "temporary_failure"}

    monkeypatch.setattr(arq_worker, "process_v2_job", _retryable_failure)
    monkeypatch.setattr(arq_worker, "WORKER_MAX_RETRIES", 1)

    internal_queue: asyncio.Queue = asyncio.Queue()
    worker_task = asyncio.create_task(arq_worker._worker_loop(internal_queue, queue_client))

    try:
        await internal_queue.put((queue_key, "receipt-1|{}", {"job_id": "retry-job-1", "_attempt": 0}))
        await asyncio.wait_for(internal_queue.join(), timeout=1.0)
    finally:
        worker_task.cancel()
        await asyncio.gather(worker_task, return_exceptions=True)

    retried = await queue_client.pop(queue_key, timeout=0)
    assert retried is not None
    _, raw = retried
    payload = json.loads(raw)
    assert payload["job_id"] == "retry-job-1"
    assert payload["_attempt"] == 1


@pytest.mark.asyncio
async def test_worker_routes_exhausted_retry_to_dlq(queue_test_doubles, monkeypatch):
    queue_client = queue_test_doubles["queue_client"]
    redis = queue_test_doubles["redis"]
    queue_key = "v2:queue:fast:q:2"

    async def _retryable_failure(_payload):
        return {"success": False, "retryable": True, "error": "retry_exhausted"}

    monkeypatch.setattr(arq_worker, "process_v2_job", _retryable_failure)
    monkeypatch.setattr(arq_worker, "WORKER_MAX_RETRIES", 1)

    internal_queue: asyncio.Queue = asyncio.Queue()
    worker_task = asyncio.create_task(arq_worker._worker_loop(internal_queue, queue_client))

    try:
        await internal_queue.put((queue_key, "receipt-2|{}", {"job_id": "retry-job-2", "_attempt": 1}))
        await asyncio.wait_for(internal_queue.join(), timeout=1.0)
    finally:
        worker_task.cancel()
        await asyncio.gather(worker_task, return_exceptions=True)

    dlq_key = dead_letter_queue_key(queue_key)
    dlq_items = await redis.lrange(dlq_key, 0, -1)
    assert len(dlq_items) == 1
    dlq_payload = json.loads(dlq_items[0])
    assert dlq_payload["job_id"] == "retry-job-2"
    assert dlq_payload["_dlq_reason"] == "retry_exhausted"
