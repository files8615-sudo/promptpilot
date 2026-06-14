import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from httpx import AsyncClient
from unittest.mock import patch
import sys
import os
import asyncio
from uuid import uuid4
from typing import Any

# Add the project root to the Python path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Test-safe config before importing app
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-ci-min-32-characters")
os.environ.setdefault("SUPABASE_JWT_SECRET", os.environ["SECRET_KEY"])
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///./test_prompt_intelligence.db"
os.environ.setdefault("SKIP_HEAVY_STARTUP", "1")
os.environ.setdefault("TESTING", "1")
# Prevent python-dotenv from loading .env.local during tests (it would override DATABASE_URL)
os.environ.setdefault("PYTHON_DOTENV_DISABLED", "1")
# Provide minimal secrets required by startup checks
os.environ.setdefault("AUDIT_LOG_HMAC_SECRET", "test-audit-secret-0123456789abcdef0123456789abcdef")
os.environ.setdefault("AEGIS_MASTER_KEY", "test-aegis-master-key-0123456789abcdef0123456789abcdef0123456789a")

from api import app
from services.auth_service import get_current_user_required
import auth
from database.models import AsyncSessionLocal, User, PromptAnalysis, UserFeedback, Base, engine
from database.service import DatabaseService
from services.queue_client import set_queue_client_for_testing
from tests.fakes.fake_redis import FakeQueueClient, FakeRedis
from services import task_queue as task_queue_service
from services import task_store as task_store_service


async def _reset_database():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

@pytest_asyncio.fixture(autouse=True)
async def reset_redis_clients():
    """Close and reset Redis clients to prevent event loop bound errors across tests."""
    import shared_state
    yield
    await shared_state.close_redis_clients()
    shared_state.rate_limit_store.clear()


@pytest.fixture(scope="function")
def client():
    """Create a synchronous test client with safe auth mocking.

    Auth stack patches applied:
    - ``auth.verify_token`` → returns valid claims for any token string.
    - ``ReplayGuard.check_and_mark`` → no-op (Redis is unavailable in CI;
      the replay guard is fail-closed in production, which would return 503
      for every Bearer-token request in a test environment).
    - ``get_current_user_required`` FastAPI dependency → requires an
      Authorization header to be present but accepts any value.
    """
    asyncio.run(_reset_database())
    from fastapi import Request, HTTPException as _HTTPException
    from middleware.zero_trust_auth import ReplayGuard

    async def _header_aware_auth(request: Request):
        """Only authenticate when an Authorization header is present."""
        if "authorization" not in request.headers:
            raise _HTTPException(status_code=401, detail="Not authenticated")
        return "test-sub-id"

    app.dependency_overrides[get_current_user_required] = _header_aware_auth

    # Patch verify_token so the zero-trust middleware accepts test Bearer tokens
    # without reaching out to Supabase JWKS.
    original_verify_token = auth.verify_token

    async def mock_verify_token(token: str):
        """Accept any test token; embed token string in jti to keep them unique.

        Includes ``plan: pro`` so routes guarded by payment plan do not return
        402 in tests that are verifying AUTHORIZATION behaviour, not billing.
        """
        return {
            "sub": "test-user-id",
            "jti": f"test-jti-{token}",
            "plan": "pro",
        }

    auth.verify_token = mock_verify_token

    async def _noop_replay(self, jti: str, expires_at: float) -> None:  # noqa: ARG001
        """No-op replay guard: Redis unavailable in CI test environment."""

    try:
        with patch.object(ReplayGuard, "check_and_mark", _noop_replay):
            with TestClient(app) as test_client:
                yield test_client
    finally:
        app.dependency_overrides.pop(get_current_user_required, None)
        auth.verify_token = original_verify_token


@pytest.fixture(scope="function")
def unique_user():
    seed = uuid4().hex[:8]
    return {
        "username": f"testuser_{seed}",
        "email": f"test_{seed}@example.com",
        "password": "password123",
    }


@pytest_asyncio.fixture(scope="function")
async def db_service():
    """Async db_service fixture that creates tables, clears data, and yields a DatabaseService."""
    await _reset_database()

    async with AsyncSessionLocal() as db:
        yield DatabaseService(db)


@pytest.fixture(scope="function")
def fake_redis() -> FakeRedis:
    return FakeRedis()


@pytest.fixture(scope="function")
def fake_queue_client(fake_redis: FakeRedis) -> FakeQueueClient:
    return FakeQueueClient(fake_redis)


@pytest.fixture(scope="function")
def queue_test_doubles(monkeypatch: pytest.MonkeyPatch, fake_redis: FakeRedis, fake_queue_client: FakeQueueClient):
    async def _passthrough_redis_call(role: str, operation, timeout_seconds: float = 0.5, fallback: Any = None):
        try:
            return await operation()
        except Exception:
            return fallback

    monkeypatch.setattr(task_queue_service, "get_queue_redis_client", lambda: fake_redis)
    monkeypatch.setattr(task_store_service, "get_queue_redis_client", lambda: fake_redis)
    monkeypatch.setattr(task_queue_service, "redis_call", _passthrough_redis_call)
    monkeypatch.setattr(task_store_service, "redis_call", _passthrough_redis_call)
    set_queue_client_for_testing(fake_queue_client)

    yield {
        "redis": fake_redis,
        "queue_client": fake_queue_client,
    }

    set_queue_client_for_testing(None)
