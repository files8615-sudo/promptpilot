import asyncio
import os
import pytest

REDIS_URL = os.getenv('REDIS_URL')

pytestmark = pytest.mark.skipif(not REDIS_URL, reason="Requires REDIS_URL environment variable pointing to a running Redis instance")


@pytest.mark.asyncio
async def test_enqueue_and_process_stream():
    from services.queue_manager_streams import enqueue, worker_loop, STREAM_KEY
    from shared_state import get_redis_client

    redis = get_redis_client()

    processed = []

    async def process_fn(payload):
        processed.append(payload)

    # ensure stream exists and group
    # enqueue a job
    xid = await enqueue({'x': 1, 'trace': 't1'}, tenant_id='test')
    assert xid

    # run a single worker iteration in background and stop after a short time
    worker_task = asyncio.create_task(worker_loop(consumer_id='test-consumer', process_fn=process_fn))
    await asyncio.sleep(1.5)
    worker_task.cancel()
    await asyncio.sleep(0.1)

    assert len(processed) >= 1
