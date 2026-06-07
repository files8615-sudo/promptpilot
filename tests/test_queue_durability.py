import json

import pytest

from services import task_queue
from services.queue_client import inflight_queue_key


@pytest.mark.asyncio
async def test_reserve_ack_moves_job_through_inflight(queue_test_doubles):
    queue_client = queue_test_doubles["queue_client"]
    redis = queue_test_doubles["redis"]

    queue_key = task_queue.select_partitioned_queue("fast", "durability-user-1")
    payload = {"job_id": "durable-1", "request": {"raw_prompt": "hello"}}

    await task_queue.enqueue_job("fast", payload, shard_key="durability-user-1")

    reserved = await queue_client.reserve([queue_key], timeout=0)
    assert reserved is not None

    reserved_queue, raw, lease_token = reserved
    assert reserved_queue == queue_key
    assert json.loads(raw)["job_id"] == "durable-1"

    inflight_items = await redis.lrange(inflight_queue_key(queue_key), 0, -1)
    assert inflight_items == [lease_token]

    acked = await queue_client.ack(queue_key, lease_token)
    assert acked is True

    inflight_items_after = await redis.lrange(inflight_queue_key(queue_key), 0, -1)
    assert inflight_items_after == []


@pytest.mark.asyncio
async def test_recover_inflight_requeues_unacked_job(queue_test_doubles):
    queue_client = queue_test_doubles["queue_client"]

    queue_key = task_queue.select_partitioned_queue("fast", "durability-user-2")
    payload = {"job_id": "durable-2", "request": {"raw_prompt": "recover me"}}

    await task_queue.enqueue_job("fast", payload, shard_key="durability-user-2")

    reserved = await queue_client.reserve([queue_key], timeout=0)
    assert reserved is not None
    _, _, lease_token = reserved

    recovered = await queue_client.recover_inflight([queue_key])
    assert recovered == 1

    # Old lease should no longer be ack-able after recovery.
    assert await queue_client.ack(queue_key, lease_token) is False

    reserved_again = await queue_client.reserve([queue_key], timeout=0)
    assert reserved_again is not None
    _, raw_again, lease_token_again = reserved_again

    assert json.loads(raw_again)["job_id"] == "durable-2"
    assert await queue_client.ack(queue_key, lease_token_again) is True
