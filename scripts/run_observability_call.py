import sys, os, json, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from api import app
from fastapi.testclient import TestClient
from tests.fakes.fake_redis import FakeRedis
from collections import deque
from routers import observability as observability_router

fake_redis = FakeRedis()
# prepare payload like test
result_trace_id = 'trace-roi-1'
trace_payload = {
    "trace_id": result_trace_id,
    "user_id": "demo-user",
    "org_id": 1,
    "created_at": time.time(),
    "workflow_profile": {"id":"compliance_review","name":"Compliance"},
    "roi_audit": {},
    "traffic_type": "partial",
    "trust_assurance": {}
}
fake_redis.kv[f"org:1:trace:{result_trace_id}"] = json.dumps(trace_payload)
fake_redis.queues["org:1:user_traces:demo-user"] = deque([result_trace_id])

class _Wrapper:
    def __init__(self, redis):
        self.redis = redis
    async def execute(self, redis_fn, fallback_value=None, timeout=0.3, label="redis_call"):
        try:
            return await redis_fn(self.redis)
        except Exception:
            return fallback_value

with TestClient(app) as client:
    client.app.state.skip_zero_trust = True
    client.app.dependency_overrides[observability_router.get_current_user_required] = lambda: "demo-user"
    # monkeypatch get_redis_wrapper
    import routers.observability as obs
    obs.get_redis_wrapper = lambda: _Wrapper(fake_redis)

    resp = client.get('/api/observability/workflow-roi-report?workflow_profile=compliance_review', headers={'X-Org-ID':'1'})
    print('status', resp.status_code)
    print('body', resp.text)
    print('headers', resp.headers)
