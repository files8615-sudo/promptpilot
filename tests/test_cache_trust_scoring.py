import pytest
import time
import json
import asyncio
from unittest.mock import AsyncMock, patch
from services.semantic_cache import SemanticCache
from services.redis_client_wrapper import get_redis_wrapper, RedisHealth, RedisHealthTracker

class MockPipeline:
    def __init__(self, parent, call_num):
        self.parent = parent
        self.call_num = call_num
        self.keys = []

    def get(self, key):
        self.keys.append(key)
        return self

    async def execute(self):
        if self.call_num == 1:
            return self.parent.get_vals
        else:
            return self.parent.rejections_vals

class MockRedis:
    def __init__(self, zrevrange_val=None, get_vals=None, rejections_vals=None):
        self.zrevrange_val = zrevrange_val or []
        self.get_vals = get_vals or []
        self.rejections_vals = rejections_vals or []
        self.pipeline_calls = 0

    async def zrevrange(self, key, start, stop):
        return self.zrevrange_val

    def pipeline(self):
        self.pipeline_calls += 1
        return MockPipeline(self, self.pipeline_calls)

    async def delete(self, *args):
        pass

    async def zrem(self, *args):
        pass

@pytest.mark.asyncio
async def test_cache_confidence_scores_and_decay(monkeypatch):
    # Enable semantic cache and mark Redis wrapper as healthy
    monkeypatch.setattr("services.semantic_cache.ENABLE_SEMANTIC_CACHE", True)
    wrapper = get_redis_wrapper()
    wrapper.health = RedisHealthTracker() # Reset to fresh healthy tracker
    
    # Mock HybridEmbedder.embed_cached
    mock_vector = [0.1] * 384
    monkeypatch.setattr("services.semantic_cache.HybridEmbedder.embed_cached", AsyncMock(return_value=mock_vector))
    
    # Mock batch_cosine_similarity to return exactly 0.99 (raw similarity)
    monkeypatch.setattr("services.semantic_cache.batch_cosine_similarity", lambda q, v: [0.99])
    
    # Prepare cache entry 10 days old (ts = now - 10 days)
    # Cosine similarity is 0.99. Decay is 10 * 0.005 = 0.05. Adjusted similarity = 0.94.
    ts_10_days_ago = time.time() - (10 * 86400)
    entry_payload = {
        "cache_id": "cache-1",
        "prompt": "Hello world complexity classification",
        "response": "Hello back!",
        "embedding": mock_vector,
        "ts": ts_10_days_ago,
        "meta": {"task_type": "general", "output_format": ""}
    }
    
    mock_redis = MockRedis(
        zrevrange_val=[b"cache-1"],
        get_vals=[json.dumps(entry_payload).encode()],
        rejections_vals=[b"0"]
    )
    
    # Inject MockRedis into the wrapper
    monkeypatch.setattr(wrapper, "get_raw_client", lambda: mock_redis)
    monkeypatch.setattr(wrapper, "_get_redis", lambda: mock_redis)
    
    cache = SemanticCache()
    res = await cache.lookup(prompt="Hello world complexity classification", org_id=1, threshold=0.90)
    
    # Validate result
    assert res is not None
    assert res["cache_hit"] is True
    # Similarity should be 0.99 - 0.05 = 0.94
    assert abs(res["similarity"] - 0.94) < 0.001
    # Confidence: adjusted similarity is 0.94. 0.94 < 0.95 and intent matches, so confidence is "low"
    assert res["confidence"] == "low"

@pytest.mark.asyncio
async def test_cache_rejection_penalties(monkeypatch):
    monkeypatch.setattr("services.semantic_cache.ENABLE_SEMANTIC_CACHE", True)
    wrapper = get_redis_wrapper()
    wrapper.health = RedisHealthTracker() # Reset to fresh healthy tracker
    
    mock_vector = [0.1] * 384
    monkeypatch.setattr("services.semantic_cache.HybridEmbedder.embed_cached", AsyncMock(return_value=mock_vector))
    monkeypatch.setattr("services.semantic_cache.batch_cosine_similarity", lambda q, v: [0.99])
    
    # 0 days old (no decay), but 1 rejection
    # Penalty is 1 * 0.02 = 0.02. Adjusted similarity = 0.97.
    entry_payload = {
        "cache_id": "cache-2",
        "prompt": "Hello world complexity classification",
        "response": "Hello back!",
        "embedding": mock_vector,
        "ts": time.time(),
        "meta": {"task_type": "general", "output_format": ""}
    }
    
    mock_redis = MockRedis(
        zrevrange_val=[b"cache-2"],
        get_vals=[json.dumps(entry_payload).encode()],
        rejections_vals=[b"1"] # 1 rejection
    )
    
    monkeypatch.setattr(wrapper, "get_raw_client", lambda: mock_redis)
    monkeypatch.setattr(wrapper, "_get_redis", lambda: mock_redis)
    
    cache = SemanticCache()
    res = await cache.lookup(prompt="Hello world complexity classification", org_id=1, threshold=0.90)
    
    assert res is not None
    assert abs(res["similarity"] - 0.97) < 0.001
    # Confidence: 0.97 similarity with intent match -> "medium"
    assert res["confidence"] == "medium"

@pytest.mark.asyncio
async def test_cache_output_validation_json(monkeypatch):
    monkeypatch.setattr("services.semantic_cache.ENABLE_SEMANTIC_CACHE", True)
    wrapper = get_redis_wrapper()
    wrapper.health = RedisHealthTracker() # Reset to fresh healthy tracker
    
    mock_vector = [0.1] * 384
    monkeypatch.setattr("services.semantic_cache.HybridEmbedder.embed_cached", AsyncMock(return_value=mock_vector))
    monkeypatch.setattr("services.semantic_cache.batch_cosine_similarity", lambda q, v: [0.99])
    
    # Invalid JSON starting with '{' and ending with '}'
    entry_payload = {
        "cache_id": "cache-3",
        "prompt": "Hello world complexity classification",
        "response": "{invalid: json}",
        "embedding": mock_vector,
        "ts": time.time(),
        "meta": {"task_type": "general", "output_format": ""}
    }
    
    mock_redis = MockRedis(
        zrevrange_val=[b"cache-3"],
        get_vals=[json.dumps(entry_payload).encode()],
        rejections_vals=[b"0"]
    )
    
    monkeypatch.setattr(wrapper, "get_raw_client", lambda: mock_redis)
    monkeypatch.setattr(wrapper, "_get_redis", lambda: mock_redis)
    
    cache = SemanticCache()
    res = await cache.lookup(prompt="Hello world complexity classification", org_id=1, threshold=0.90)
    
    # Invalid JSON validation should fail and return None (miss)
    assert res is None
