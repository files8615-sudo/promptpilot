import pytest
import asyncio

from services.distributed_semaphore import DistributedProviderSemaphore


@pytest.mark.asyncio
async def test_local_semaphore_basic():
    sem = DistributedProviderSemaphore("test", redis_client=None, quota=2)

    # Acquire twice should succeed
    assert await sem.acquire(timeout=0.1)
    assert await sem.acquire(timeout=0.1)

    # Third acquire should time out
    assert not await sem.acquire(timeout=0.2)

    # Release one and acquire again
    await sem.release()
    assert await sem.acquire(timeout=0.1)


@pytest.mark.asyncio
async def test_concurrent_acquire_release():
    sem = DistributedProviderSemaphore("test2", redis_client=None, quota=3)

    results = []

    async def worker(i):
        got = await sem.acquire(timeout=1.0)
        results.append((i, got))
        if got:
            # Hold briefly
            await asyncio.sleep(0.05)
            await sem.release()

    tasks = [asyncio.create_task(worker(i)) for i in range(5)]
    await asyncio.gather(*tasks)
    # At least 3 workers should have succeeded
    assert sum(1 for _, r in results if r) >= 3
