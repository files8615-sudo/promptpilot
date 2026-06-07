"""
test_redis_degradation.py
==========================
Verifies that the system:
  1. Still processes requests when Redis is unavailable (fail-open).
  2. Attaches X-Idempotency-Degraded: true to every response while Redis is down.
  3. Does NOT double-bill a user when the same Idempotency-Key is retried
     under degraded conditions (idempotency falls back to CostLedger uniqueness).
"""
import pytest
import uuid
import sys
import os
import sqlite3
import time
import asyncio
import re

# ---------------------------------------------------------------------------
# Ensure env vars are set before any project imports
# ---------------------------------------------------------------------------
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-ci-min-32-characters")
os.environ.setdefault("SUPABASE_JWT_SECRET", os.environ["SECRET_KEY"])
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./test_prompt_intelligence.db")

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient
from api import app
from database.models import engine
from services.request_executor import ExecutionResult, RequestExecutor
import shared_state
import middleware.idempotency
import middleware.tenant
import middleware.tenant_rbac


# ---------------------------------------------------------------------------
# DB path helper
# ---------------------------------------------------------------------------

def _get_db_path() -> str:
    """Extract the SQLite file path from the engine URL."""
    raw = str(engine.url)
    # Matches: sqlite+aiosqlite:///./some.db  OR  sqlite+aiosqlite:////abs/path.db
    m = re.match(r"sqlite(?:\+aiosqlite)?://+(?:\./)?(.*)", raw)
    path = m.group(1) if m else raw
    if not os.path.isabs(path):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), path)
    return path


def _get_quota_sync(user_id: int, db_path: str) -> int:
    """Read max(quota_used) for this user from all active subscriptions (sync, no ORM)."""
    with sqlite3.connect(db_path, timeout=5) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        rows = conn.execute(
            "SELECT quota_used FROM subscriptions WHERE user_id = ? AND active = 1",
            (user_id,)
        ).fetchall()
        if not rows:
            return 0
        return max(int(r[0] or 0) for r in rows)


def _seed_db_sync(db_path: str) -> int:
    """
    Wipe all tables, re-create schema using asyncio.run (just once), and
    insert the minimum data needed for the test using raw SQL.
    Returns the user_id of the seeded user.
    """
    # Step 1: use asyncio.run to drop/recreate tables via SQLAlchemy metadata.
    # This is safe because it runs before TestClient's event loop starts.
    async def _recreate():
        from database.models import Base, AsyncSessionLocal
        await engine.dispose()
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)
        await engine.dispose()

    asyncio.run(_recreate())

    # Step 2: insert seed data via raw sqlite3 (no event-loop dependency).
    from datetime import datetime, timezone, timedelta
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    period_end = (datetime.now(timezone.utc) + timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")

    with sqlite3.connect(db_path, timeout=5) as conn:
        conn.execute("PRAGMA journal_mode=WAL")

        # Insert free plan
        conn.execute(
            "INSERT OR IGNORE INTO plans (code, name, monthly_prompt_limit, max_workspaces, price_inr, active, created_at) "
            "VALUES ('free', 'Free', 20, 1, 0.0, 1, ?)",
            (now,)
        )
        plan_id = conn.execute("SELECT id FROM plans WHERE code='free'").fetchone()[0]

        # Insert test user
        conn.execute(
            "INSERT INTO users (username, email, hashed_password, is_active, consent_tos, prompt_cache_opt_in, created_at, updated_at) "
            "VALUES ('testuser_degraded', 'degraded@example.com', 'hashed_password_123', 1, 1, 1, ?, ?)",
            (now, now)
        )
        user_id = conn.execute(
            "SELECT id FROM users WHERE username='testuser_degraded'"
        ).fetchone()[0]

        # Insert subscription
        conn.execute(
            "INSERT INTO subscriptions (user_id, organization_id, org_id, plan_id, active, quota_used, "
            "period_start, period_end, payment_provider, external_customer_id, created_at) "
            "VALUES (?, NULL, NULL, ?, 1, 0, ?, ?, '', '', ?)",
            (user_id, plan_id, now, period_end, now)
        )
        conn.commit()
        return user_id


# ---------------------------------------------------------------------------
# Mock executor (bypasses real LLM calls, uses tiny token counts)
# ---------------------------------------------------------------------------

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
            tokens_before_compression=10,
            tokens_after_compression=8,
            compression_pct=20.0,
            tokens_in=10,
            tokens_out=5,
            actual_cost_usd=0.0005,
            latency_ms=10,
            roi_score=0.2,
            cost_saved_usd=0.0001,
            best_prompt="Mock optimized prompt for redis degradation test.",
            compliance_report={},
            trace_events=[],
        )


# ---------------------------------------------------------------------------
# Main test  (sync -- avoids event-loop conflicts with TestClient)
# ---------------------------------------------------------------------------

def test_redis_unavailable_degradation(monkeypatch):
    """
    Scenario
    --------
    * Redis is completely unavailable (all clients return None).
    * Two HTTP POST requests are sent with the same Idempotency-Key.

    Expectations
    ------------
    * Both requests return HTTP 200.
    * Both responses carry  X-Idempotency-Degraded: true.
    * Billing fires exactly once (no duplicate quota consumption).
    """
    db_path = _get_db_path()
    print(f"\n[TEST] DB path: {db_path}")

    user_id = _seed_db_sync(db_path)
    print(f"[TEST] Seeded user_id={user_id}")

    # Verify seed
    with sqlite3.connect(db_path, timeout=3) as conn:
        rows = conn.execute(
            "SELECT id, user_id, quota_used FROM subscriptions WHERE user_id=?",
            (user_id,)
        ).fetchall()
        print(f"[TEST] Subscriptions after seed: {rows}")
    assert len(rows) == 1, f"Expected 1 subscription after seed, got {rows}"

    # ── 1. Kill Redis everywhere ────────────────────────────────────────────
    monkeypatch.setattr(shared_state, "get_cache_redis_client", lambda: None)
    monkeypatch.setattr(shared_state, "redis_client", None)
    monkeypatch.setattr(middleware.idempotency, "_get_redis", lambda: None)

    # Stub TenantMiddleware's redis_wrapper to always fall back to local limiter.
    from services import redis_client_wrapper as rcw

    class _NullWrapper:
        async def execute(self, fn, *, fallback_value=None):
            return fallback_value

    _nw = _NullWrapper()
    monkeypatch.setattr(rcw, "get_redis_wrapper", lambda: _nw)

    # Also patch the already-instantiated TenantMiddleware wrapper if found.
    try:
        from middleware.tenant import TenantMiddleware
        _mw_app = app
        while hasattr(_mw_app, "app"):
            if isinstance(_mw_app, TenantMiddleware):
                _mw_app.redis_wrapper = _nw
                break
            _mw_app = _mw_app.app
    except Exception:
        pass

    # ── 2. Auth mocks ────────────────────────────────────────────────────────
    from services.auth_service import get_current_user_required
    app.dependency_overrides[get_current_user_required] = lambda: "test-sub-id"

    async def mock_resolve(*args, **kwargs):
        return user_id

    import services.auth_service
    import services.policy_engine
    monkeypatch.setattr(services.auth_service, "resolve_local_user_id_from_sub", mock_resolve)
    monkeypatch.setattr(services.policy_engine, "resolve_local_user_id_from_sub", mock_resolve)

    async def mock_get_tenant(*args, **kwargs):
        return "test-tenant"

    monkeypatch.setattr(middleware.tenant, "get_tenant_from_request", mock_get_tenant)
    monkeypatch.setattr(middleware.tenant_rbac, "get_tenant_from_request", mock_get_tenant)

    # ── 3. Swap in the mock executor ─────────────────────────────────────────
    import services.request_executor
    import routers.prompts._execution
    monkeypatch.setattr(services.request_executor, "get_request_executor", lambda: MockExecutor())
    monkeypatch.setattr(routers.prompts._execution, "get_request_executor", lambda: MockExecutor())

    # ── 4. Issue requests via TestClient ────────────────────────────────────
    request_id = f"degradation-test-{uuid.uuid4().hex[:8]}"
    payload = {
        "prompt": "Hello world, testing Redis degradation resilience.",
        "request_id": request_id,
        "target_mode": "fast",
        "organization_id": None,
    }
    headers = {
        "Idempotency-Key": request_id,
        "X-Tenant-ID": "test-tenant",
        "Authorization": "Bearer mock-token",
    }

    with TestClient(app) as client:
        client.app.state.skip_zero_trust = False

        # ── First request ────────────────────────────────────────────────────
        response1 = client.post("/api/analyze-prompt", json=payload, headers=headers)
        assert response1.status_code == 200, (
            f"Expected 200, got {response1.status_code}: {response1.text[:400]}"
        )
        degraded_h1 = (
            response1.headers.get("x-idempotency-degraded")
            or response1.headers.get("X-Idempotency-Degraded")
        )
        assert degraded_h1 == "true", (
            "First response must carry X-Idempotency-Degraded: true when Redis is down. "
            f"Actual headers: {dict(response1.headers)}"
        )
        assert "best_prompt" in response1.json(), "Response body must contain 'best_prompt'"

        # ── Poll for background billing task commit ───────────────────────────
        # TestClient background tasks run async in anyio thread -- poll briefly.
        initial_quota = 0
        for attempt in range(40):
            initial_quota = _get_quota_sync(user_id, db_path)
            with sqlite3.connect(db_path, timeout=2) as _c:
                all_subs = _c.execute(
                    "SELECT id, user_id, quota_used, active FROM subscriptions"
                ).fetchall()
            print(f"[POLL] attempt {attempt}: max_quota={initial_quota} subs={all_subs}")
            if initial_quota > 0:
                break
            time.sleep(0.15)

        assert initial_quota > 0, (
            "Quota was not incremented after the first request -- "
            "background billing task may have failed to commit."
        )

        # ── Second (duplicate) request ───────────────────────────────────────
        response2 = client.post("/api/analyze-prompt", json=payload, headers=headers)
        assert response2.status_code == 200, (
            f"Retry expected 200, got {response2.status_code}: {response2.text[:400]}"
        )
        degraded_h2 = (
            response2.headers.get("x-idempotency-degraded")
            or response2.headers.get("X-Idempotency-Degraded")
        )
        assert degraded_h2 == "true", (
            "Retry response must also carry X-Idempotency-Degraded: true"
        )

        # Allow background task for the retry to settle
        time.sleep(2.0)

        # ── No duplicate billing ─────────────────────────────────────────────
        final_quota = _get_quota_sync(user_id, db_path)
        print(f"[TEST] initial_quota={initial_quota}, final_quota={final_quota}")
        assert final_quota == initial_quota, (
            f"Duplicate billing detected: quota changed from "
            f"{initial_quota} to {final_quota} after retry."
        )

    # Cleanup dependency overrides
    app.dependency_overrides = {}
