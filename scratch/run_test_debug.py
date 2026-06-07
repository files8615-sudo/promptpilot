"""Quick diagnostic: run the redis degradation test inline and print exceptions clearly."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("SECRET_KEY", "test-secret-key-for-ci-min-32-characters")
os.environ.setdefault("SUPABASE_JWT_SECRET", os.environ["SECRET_KEY"])
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./test_prompt_intelligence.db")

import asyncio
import uuid
from fastapi.testclient import TestClient
from unittest.mock import MagicMock

from api import app
from database.models import AsyncSessionLocal, User, Base, engine, Plan, Subscription
from governance_service import GovernanceService
from services.request_executor import ExecutionResult, RequestExecutor
import shared_state
import middleware.idempotency
import middleware.tenant


async def _reset_database():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)


class MockExecutor(RequestExecutor):
    async def execute(self, prompt_request, user_id, trace_id):
        return ExecutionResult(
            trace_id=trace_id,
            request_id=getattr(prompt_request, "request_id", str(uuid.uuid4())),
            user_id=user_id,
            complexity_score=0.5,
            tier_selected="fast",
            model_selected="llama-3.1-8b-instant",
            provider_selected="groq",
            routing_reason="test",
            estimated_cost_usd=0.001,
            guardrail_action_reason=None,
            tokens_before_compression=100,
            tokens_after_compression=80,
            compression_pct=20.0,
            tokens_in=85,
            tokens_out=50,
            actual_cost_usd=0.0005,
            latency_ms=100,
            roi_score=0.2,
            cost_saved_usd=0.0001,
            best_prompt="This is a mock optimized prompt result for testing.",
            compliance_report={},
            trace_events=[]
        )


async def setup():
    await _reset_database()
    async with AsyncSessionLocal() as db:
        gov = GovernanceService(db)
        await gov.ensure_default_plan()
        user = User(username="testuser", email="test@example.com", hashed_password="hashed_password_123")
        db.add(user)
        await db.flush()
        await gov.get_or_create_subscription(user.id)
        await db.commit()
        return user.id


async def main():
    user_id = await setup()
    print(f"user_id={user_id}")

    # Patch monkeypatches manually
    shared_state.get_cache_redis_client = lambda: None
    middleware.idempotency._get_redis = lambda: None
    shared_state.redis_client = None

    from services.auth_service import get_current_user_required
    app.dependency_overrides[get_current_user_required] = lambda: "test-sub-id"

    async def mock_resolve(*args, **kwargs):
        return user_id

    import services.auth_service
    import services.policy_engine
    services.auth_service.resolve_local_user_id_from_sub = mock_resolve
    services.policy_engine.resolve_local_user_id_from_sub = mock_resolve

    async def mock_get_tenant(*args, **kwargs):
        return "test-tenant"
    middleware.tenant.get_tenant_from_request = mock_get_tenant

    import routers.prompts
    routers.prompts.get_request_executor = lambda: MockExecutor()

    with TestClient(app) as client:
        request_id = "test-req-degradation-123"
        payload = {
            "prompt": "Hello world, this is a test prompt for redis degradation.",
            "request_id": request_id,
            "target_mode": "fast",
            "organization_id": None
        }
        headers = {
            "Idempotency-Key": request_id,
            "X-Tenant-ID": "test-tenant",
            "Authorization": "Bearer mock-token"
        }

        print("--- Sending first request ---")
        try:
            response = client.post("/api/analyze-prompt", json=payload, headers=headers)
            print(f"Status: {response.status_code}")
            print(f"Headers: {dict(response.headers)}")
            print(f"X-Idempotency-Degraded: {response.headers.get('X-Idempotency-Degraded')}")
            if response.status_code != 200:
                print(f"Body: {response.text[:500]}")
        except Exception as e:
            print(f"REQUEST EXCEPTION: {type(e).__name__}: {e}")
            import traceback
            traceback.print_exc()


asyncio.run(main())
