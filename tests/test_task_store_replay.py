import pytest

from services import task_store


@pytest.mark.asyncio
async def test_append_job_event_event_ids_are_contiguous(queue_test_doubles):
    job_id = "replay-job-ids"
    org_id = 101

    await task_store.append_job_event(job_id, org_id, {"type": "status", "status": "queued"})
    await task_store.append_job_event(job_id, org_id, {"type": "status", "status": "running"})
    await task_store.append_job_event(job_id, org_id, {"type": "chunk", "delta": "abc"})

    events, cursor = await task_store.get_job_events_since(job_id, org_id, -1)

    assert [event["event_id"] for event in events] == [0, 1, 2]
    assert cursor == 2


@pytest.mark.asyncio
async def test_get_job_events_since_honors_cursor(queue_test_doubles):
    job_id = "replay-job-cursor"
    org_id = 202

    await task_store.append_job_event(job_id, org_id, {"type": "status", "status": "queued"})
    await task_store.append_job_event(job_id, org_id, {"type": "status", "status": "running"})
    await task_store.append_job_event(job_id, org_id, {"type": "done", "status": "completed", "result": {"best_prompt": "ok"}})

    events_after_zero, cursor_after_zero = await task_store.get_job_events_since(job_id, org_id, 0)
    assert [event["event_id"] for event in events_after_zero] == [1, 2]
    assert cursor_after_zero == 2

    events_after_cursor, final_cursor = await task_store.get_job_events_since(job_id, org_id, cursor_after_zero)
    assert events_after_cursor == []
    assert final_cursor == 2
