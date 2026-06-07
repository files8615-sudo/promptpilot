import pytest
import asyncio

from services.durable_job import DurableJobProcessor


@pytest.mark.asyncio
async def test_module_loads_and_methods_exist():
    proc = DurableJobProcessor(lease_seconds=10)
    assert hasattr(proc, "try_reserve")
    assert hasattr(proc, "commit_and_release")
    assert hasattr(proc, "recover_orphaned")

    # Ensure renew loop coroutine can be scheduled/cancelled without DB in this unit test
    # We won't call try_reserve (requires DB), but ensure internal structures are usable.
    coro = proc._renew_lease_loop("00000000-0000-0000-0000-000000000000", 1)
    task = asyncio.create_task(coro)
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
