import json

import pytest

from routers import jobs as jobs_router
from api import app


@pytest.mark.asyncio
async def test_stream_replays_catchup_after_subscribe_race(client, monkeypatch, queue_test_doubles):
    """Covers race where an event lands between initial replay and pubsub subscribe."""
    # Mock auth dependency
    app.dependency_overrides[jobs_router.get_current_user_optional] = lambda: "sub-test-user"
    
    calls = []

    async def _fake_get_job_events_since(job_id: str, org_id: int, cursor: int):
        calls.append((job_id, org_id, cursor))
        # First call is the initial replay: empty.
        if len(calls) == 1:
            return [], cursor
        # Second call is post-subscribe catch-up: terminal completion appears.
        return [
            {
                "job_id": job_id,
                "event_id": 0,
                "type": "done",
                "status": "completed",
                "result": {"best_prompt": "ok"},
            }
        ], 0

    async def _fake_get_job_state(job_id: str, org_id: int):
        return {"job_id": job_id, "org_id": org_id, "status": "running", "requested_by": "sub-test-user"}

    monkeypatch.setattr(jobs_router, "get_job_events_since", _fake_get_job_events_since)
    monkeypatch.setattr(jobs_router, "get_job_state", _fake_get_job_state)
    monkeypatch.setattr(jobs_router, "get_queue_redis_client", lambda: queue_test_doubles["redis"])
    monkeypatch.setattr(jobs_router, "get_requested_org_id", lambda request=None: 111)

    response = client.get("/v2/jobs/race-job/events")

    assert response.status_code == 200
    body = response.text
    assert "event: done" in body
    assert '"status": "completed"' in body

    # Verify we did both phases: replay first, then post-subscribe catch-up.
    assert len(calls) >= 2
    assert calls[0] == ("race-job", 111, -1)
    assert calls[1][0] == "race-job"

    # Parse SSE payload to ensure it contains terminal event_id and status.
    data_lines = [line for line in body.splitlines() if line.startswith("data: ")]
    assert data_lines
    payload = json.loads(data_lines[-1][len("data: "):])
    assert payload["event_id"] == 0
    assert payload["status"] == "completed"
    
    # Cleanup
    app.dependency_overrides.pop(jobs_router.get_current_user_optional, None)
