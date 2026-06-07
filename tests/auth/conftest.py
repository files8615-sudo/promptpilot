"""
tests/auth/conftest.py — Auth test fixtures using FastAPI dependency_overrides

Replaces the removed runtime test bypasses (X-Test-User, TESTING env vars).
All test auth injection goes through dependency_overrides ONLY.

Usage in tests:
    from tests.auth.conftest import mock_user_auth, mock_admin_auth

    @pytest.mark.asyncio
    async def test_something(client_with_user_auth):
        resp = await client_with_user_auth.get("/api/v1/something")
        assert resp.status_code == 200
"""
from __future__ import annotations

import asyncio
import time
import uuid
from typing import AsyncGenerator, Optional
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport


# ── Canonical mock AuthContext ─────────────────────────────────────────────

def _make_auth_context(
    user_id: str = "test-user-uuid",
    plan_code: str = "pro",
    is_service_call: bool = False,
    scopes: Optional[list] = None,
) -> object:
    """Build a mock AuthContext dataclass instance."""
    try:
        from middleware.zero_trust_auth import AuthContext
        return AuthContext(
            user_id=user_id,
            service_id=None,
            plan_code=plan_code,
            jti=str(uuid.uuid4()),
            issued_at=time.time(),
            expires_at=time.time() + 3600,
            spiffe_id=None,
            is_service_call=is_service_call,
            request_id=str(uuid.uuid4()),
        )
    except ImportError:
        # Fallback: plain namespace object
        import types
        ctx = types.SimpleNamespace(
            user_id=user_id, service_id=None, plan_code=plan_code,
            jti=str(uuid.uuid4()), issued_at=time.time(),
            expires_at=time.time() + 3600, spiffe_id=None,
            is_service_call=is_service_call, request_id=str(uuid.uuid4()),
        )
        return ctx


# ── Dependency override factories ──────────────────────────────────────────

def override_get_current_user_required(user_id: str = "test-user-uuid"):
    """Return an override for get_current_user_required that returns user_id."""
    async def _override(*args, **kwargs) -> str:
        return user_id
    return _override


def override_get_current_user_optional(user_id: str = "test-user-uuid"):
    async def _override(*args, **kwargs) -> Optional[str]:
        return user_id
    return _override


def override_get_current_user_id(user_id: int = 1):
    async def _override(*args, **kwargs) -> int:
        return user_id
    return _override


def override_get_current_user_payload(
    user_id: str = "test-user-uuid",
    roles: Optional[list] = None,
    plan: str = "pro",
):
    async def _override(*args, **kwargs) -> dict:
        return {
            "sub": user_id,
            "mfa_verified": True,
            "roles": roles or ["user"],
            "plan": plan,
        }
    return _override


def override_require_admin_role(user_id: str = "test-admin-uuid"):
    async def _override(*args, **kwargs) -> str:
        return user_id
    return _override


# ── Middleware bypass: inject AuthContext on request.state ─────────────────

class _MockZeroTrustMiddleware:
    """Replaces ZeroTrustMiddleware in tests — skips auth, injects mock AuthContext."""

    def __init__(self, app, auth_ctx=None):
        self.app = app
        self.auth_ctx = auth_ctx or _make_auth_context()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            from starlette.requests import Request
            request = Request(scope, receive)
            request.state.auth = self.auth_ctx
            request.state.trust_zone = "user"
            request.state.request_id = str(uuid.uuid4())
        await self.app(scope, receive, send)


# ── Pytest fixtures ────────────────────────────────────────────────────────

@pytest.fixture
def app_with_user_auth():
    """FastAPI app with all auth dependencies overridden to a standard test user."""
    from api import app
    from services.auth_service import get_current_user_required, get_current_user_optional, get_current_user_id
    from dependencies import get_current_user_payload

    overrides = {
        get_current_user_required: override_get_current_user_required("test-user"),
        get_current_user_optional: override_get_current_user_optional("test-user"),
        get_current_user_id: override_get_current_user_id(1),
        get_current_user_payload: override_get_current_user_payload("test-user"),
    }

    original = dict(app.dependency_overrides)
    app.dependency_overrides.update(overrides)
    yield app
    app.dependency_overrides = original


@pytest.fixture
def app_with_admin_auth():
    """FastAPI app with admin auth overrides."""
    from api import app
    from services.auth_service import (
        get_current_user_required, get_current_user_optional,
        get_current_user_id, require_admin_role,
    )
    from dependencies import get_current_user_payload

    overrides = {
        get_current_user_required: override_get_current_user_required("test-admin"),
        get_current_user_optional: override_get_current_user_optional("test-admin"),
        get_current_user_id: override_get_current_user_id(1),
        get_current_user_payload: override_get_current_user_payload(
            "test-admin", roles=["admin"], plan="pro"
        ),
        require_admin_role: override_require_admin_role("test-admin"),
    }

    original = dict(app.dependency_overrides)
    app.dependency_overrides.update(overrides)
    yield app
    app.dependency_overrides = original


@pytest_asyncio.fixture
async def client_with_user_auth(app_with_user_auth) -> AsyncGenerator[AsyncClient, None]:
    """Async HTTP client authenticated as a standard test user."""
    async with AsyncClient(
        transport=ASGITransport(app=app_with_user_auth),
        base_url="http://testserver",
    ) as client:
        yield client


@pytest_asyncio.fixture
async def client_with_admin_auth(app_with_admin_auth) -> AsyncGenerator[AsyncClient, None]:
    """Async HTTP client authenticated as an admin test user."""
    async with AsyncClient(
        transport=ASGITransport(app=app_with_admin_auth),
        base_url="http://testserver",
    ) as client:
        yield client
