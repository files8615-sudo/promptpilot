import pytest

from api import app
from routers import jobs as jobs_router


@pytest.fixture(scope="function")
def _override_auth():
    app.dependency_overrides[jobs_router.get_current_user_required] = lambda: "sub-test-user"
    app.dependency_overrides[jobs_router.get_current_user_optional] = lambda: "sub-test-user"
    yield
    app.dependency_overrides.pop(jobs_router.get_current_user_required, None)
    app.dependency_overrides.pop(jobs_router.get_current_user_optional, None)


def test_v2_analyze_respects_idempotency_key(client, monkeypatch, queue_test_doubles, _override_auth):
    enqueued = []

    async def _noop_rate_limit(*args, **kwargs):
        return None

    async def _normal_admission():
        return {"state": "normal", "load_tier": "normal"}

    async def _priority(_subject: str):
        return "normal"

    async def _fake_enqueue(queue_name, payload, shard_key=None):
        enqueued.append(payload)

    async def _fake_mark_queued(job_id, queue_name, requested_by=None, org_id=None):
        return None

    async def _fake_get_job_state(job_id, org_id):
        if enqueued and job_id == enqueued[0]["job_id"]:
            return {
                "job_id": job_id,
                "org_id": org_id,
                "status": "queued",
                "queue": enqueued[0]["queue"],
                "created_at": enqueued[0]["created_at"],
            }
        return None

    monkeypatch.setattr(jobs_router, "enforce_rate_limit", _noop_rate_limit)
    monkeypatch.setattr(jobs_router, "get_admission_state", _normal_admission)
    monkeypatch.setattr(jobs_router, "_resolve_user_priority", _priority)
    monkeypatch.setattr(jobs_router, "enqueue_job", _fake_enqueue)
    monkeypatch.setattr(jobs_router, "mark_job_queued", _fake_mark_queued)
    monkeypatch.setattr(jobs_router, "get_job_state", _fake_get_job_state)
    monkeypatch.setattr(jobs_router, "get_cache_redis_client", lambda: queue_test_doubles["redis"])

    body = {
        "raw_prompt": "Write a deterministic architecture brief for an API gateway",
        "target_mode": "pro",
        "enable_optimization": False,
    }
    headers = {"X-Idempotency-Key": "idem-abc-123"}

    first = client.post("/v2/jobs/analyze", json=body, headers=headers)
    assert first.status_code == 200

    second = client.post("/v2/jobs/analyze", json=body, headers=headers)
    assert second.status_code == 200

    first_payload = first.json()
    second_payload = second.json()

    assert first_payload["job_id"] == second_payload["job_id"]
    assert len(enqueued) == 1


def test_v2_analyze_rejects_when_budget_would_be_exceeded(client, monkeypatch, queue_test_doubles, _override_auth):
    async def _noop_rate_limit(*args, **kwargs):
        return None

    async def _normal_admission():
        return {"state": "normal", "load_tier": "normal"}

    async def _priority(_subject: str):
        return "normal"

    async def _fake_enqueue(*args, **kwargs):
        raise AssertionError("enqueue_job should not run when admission rejects")

    monkeypatch.setattr(jobs_router, "enforce_rate_limit", _noop_rate_limit)
    monkeypatch.setattr(jobs_router, "get_admission_state", _normal_admission)
    monkeypatch.setattr(jobs_router, "_resolve_user_priority", _priority)
    monkeypatch.setattr(jobs_router, "enqueue_job", _fake_enqueue)
    monkeypatch.setattr(jobs_router, "get_cache_redis_client", lambda: queue_test_doubles["redis"])
    monkeypatch.setattr(jobs_router, "_estimate_admission_cost", lambda payload: 1.0)

    queue_test_doubles["redis"].kv["budget_usd:sub-test-user"] = "10.0"

    response = client.post(
        "/v2/jobs/analyze",
        json={
            "raw_prompt": "Generate a full product requirements document with launch plan",
            "target_mode": "architect",
            "enable_optimization": True,
        },
    )

    assert response.status_code == 402
    assert response.json()["detail"] == "cost_budget_exceeded"
