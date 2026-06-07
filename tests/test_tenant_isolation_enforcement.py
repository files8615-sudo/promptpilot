import json

import pytest

from services.cache_service import PromptCacheService
from services.observability_trace_store import persist_trace_payload
from services.task_store import get_job_state_for_requester, mark_job_queued
from tests.fakes.fake_redis import FakeRedis


class _MiniCacheRedis:
    def __init__(self):
        self.kv = {}
        self.lists = {}

    async def get(self, key: str):
        return self.kv.get(key)

    async def setex(self, key: str, _ttl: int, value: str):
        self.kv[key] = value
        return True

    async def lpush(self, key: str, value: str):
        items = self.lists.setdefault(key, [])
        items.insert(0, value)
        return len(items)

    async def ltrim(self, key: str, start: int, end: int):
        items = self.lists.setdefault(key, [])
        if end == -1:
            end = len(items) - 1
        self.lists[key] = items[start : end + 1]
        return True

    async def lrange(self, key: str, start: int, end: int):
        items = self.lists.get(key, [])
        if end == -1:
            end = len(items) - 1
        return items[start : end + 1]


@pytest.mark.asyncio
async def test_prompt_cache_isolation_requires_org(monkeypatch: pytest.MonkeyPatch):
    fake_cache = _MiniCacheRedis()
    monkeypatch.setattr("services.cache_service._get_redis", lambda: fake_cache)

    payload = {"best_prompt": "tenant-a"}
    await PromptCacheService.set_cached_analysis("same prompt", payload.copy(), target_mode="auto", org_id=101)
    await PromptCacheService.set_cached_analysis("same prompt", {"best_prompt": "tenant-b"}, target_mode="auto", org_id=202)

    hit_a = await PromptCacheService.get_cached_analysis("same prompt", target_mode="auto", org_id=101)
    hit_b = await PromptCacheService.get_cached_analysis("same prompt", target_mode="auto", org_id=202)
    hit_missing = await PromptCacheService.get_cached_analysis("same prompt", target_mode="auto", org_id=None)

    assert hit_a is not None and hit_a["best_prompt"] == "tenant-a"
    assert hit_b is not None and hit_b["best_prompt"] == "tenant-b"
    assert hit_missing is None


@pytest.mark.asyncio
async def test_job_state_isolation_by_requester_and_org(queue_test_doubles):
    await mark_job_queued("job-1", "fast", requested_by="user-a", org_id=7001)

    owned = await get_job_state_for_requester("job-1", 7001, "user-a")
    wrong_user = await get_job_state_for_requester("job-1", 7001, "user-b")
    wrong_org = await get_job_state_for_requester("job-1", 7002, "user-a")

    assert owned is not None
    assert owned["requested_by"] == "user-a"
    assert wrong_user is None
    assert wrong_org is None


@pytest.mark.asyncio
async def test_trace_persistence_requires_org_and_scopes_keys():
    fake_redis = FakeRedis()
    trace_payload = {"trace_id": "trace-abc", "cost_usd": 0.1}

    with pytest.raises(ValueError):
        await persist_trace_payload(trace_payload.copy(), user_id="user-a", org_id=None, redis_client=fake_redis)

    await persist_trace_payload(trace_payload.copy(), user_id="user-a", org_id=9001, redis_client=fake_redis)

    stored = await fake_redis.get("org:9001:trace:trace-abc")
    assert stored is not None
    assert json.loads(stored)["org_id"] == 9001
