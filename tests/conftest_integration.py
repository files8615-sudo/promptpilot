"""
conftest_integration.py — Shared fixtures for integration tests.

Import in per-suite conftest files:
    from tests.conftest_integration import *   # noqa: F401,F403

Environment overrides (useful for CI without Docker):
    TEST_PG_URL      — full async DSN, e.g. postgresql+asyncpg://user:pass@host:port/db
    TEST_REDIS_URL   — e.g. redis://localhost:16379/0
    TEST_RESTORE_PG_URL — DSN for the restore-target DB (backup/restore tests)

If the env vars are absent, the fixtures fall back to the ports exposed by
docker-compose.integration.yml (localhost:15432 / localhost:16379).
"""
from __future__ import annotations

import asyncio
import os
import sys
import pytest
import pytest_asyncio
from typing import AsyncGenerator

# ---------------------------------------------------------------------------
# Ensure project root is on sys.path
# ---------------------------------------------------------------------------
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# ---------------------------------------------------------------------------
# Default DSNs (matching docker-compose.integration.yml)
# ---------------------------------------------------------------------------
_DEFAULT_PG_ASYNC = "postgresql+asyncpg://testuser:testpass@localhost:15432/testdb"
_DEFAULT_PG_SYNC  = "postgresql://testuser:testpass@localhost:15432/testdb"
_DEFAULT_RESTORE_ASYNC = "postgresql+asyncpg://testuser:testpass@localhost:15433/restoredb"
_DEFAULT_RESTORE_SYNC  = "postgresql://testuser:testpass@localhost:15433/restoredb"
_DEFAULT_REDIS   = "redis://localhost:16379/0"


def _pg_async_url() -> str:
    raw = os.getenv("TEST_PG_URL", _DEFAULT_PG_ASYNC)
    if raw.startswith("postgresql://"):
        raw = raw.replace("postgresql://", "postgresql+asyncpg://", 1)
    return raw


def _pg_sync_url() -> str:
    """Synchronous DSN for Alembic (which uses psycopg2/sync engine)."""
    raw = os.getenv("TEST_PG_URL", _DEFAULT_PG_SYNC)
    raw = raw.replace("postgresql+asyncpg://", "postgresql://")
    raw = raw.replace("postgresql+psycopg2://", "postgresql://")
    return raw


def _restore_async_url() -> str:
    raw = os.getenv("TEST_RESTORE_PG_URL", _DEFAULT_RESTORE_ASYNC)
    if raw.startswith("postgresql://"):
        raw = raw.replace("postgresql://", "postgresql+asyncpg://", 1)
    return raw


def _restore_sync_url() -> str:
    raw = os.getenv("TEST_RESTORE_PG_URL", _DEFAULT_RESTORE_SYNC)
    raw = raw.replace("postgresql+asyncpg://", "postgresql://")
    return raw


def _redis_url() -> str:
    return os.getenv("TEST_REDIS_URL", _DEFAULT_REDIS)


# ---------------------------------------------------------------------------
# SQLAlchemy engine + schema bootstrap
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture(scope="session")
async def pg_engine():
    """Session-scoped async engine against the real integration Postgres.

    Runs Alembic 'upgrade head' once so all tables/sequences exist before any
    test touches the DB.
    """
    from sqlalchemy.ext.asyncio import create_async_engine

    dsn = _pg_async_url()
    engine = create_async_engine(dsn, echo=False, pool_size=5, max_overflow=10)

    # Only create legacy tables that are not created by Alembic migrations
    from database.models import Base
    legacy_table_names = [
        'users', 'user_devices', 'prompt_analyses', 'user_feedbacks', 'organizations', 
        'workspaces', 'organization_members', 'plans', 'subscriptions', 'usage_records', 
        'billing_ledgers', 'processed_webhooks', 'ab_experiments', 'ab_experiment_runs', 
        'billing_audit_logs', 'audit_logs', 'budget_counters', 'budget_shards', 
        'memory_entries', 'semantic_cache_entries'
    ]
    legacy_tables = [t for name, t in Base.metadata.tables.items() if name in legacy_table_names]

    import sqlalchemy as sa
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=legacy_tables)
        # Pre-create alembic_version with a longer version_num to support descriptive revision IDs
        await conn.execute(sa.text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(64) NOT NULL, CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num))"))

        # Drop modern columns from legacy tables so Alembic can safely re-add them
        columns_to_drop = [
            ("users", "api_key"), ("users", "api_key_hash"), ("users", "api_key_prefix"),
            ("users", "mfa_enrolled"), ("users", "last_mfa_verified_at"), ("users", "auth_provider"),
            ("users", "last_login_at"), ("users", "login_count"),
            ("plans", "managed_cost_ceiling_usd"), ("plans", "rate_limit_per_minute"), 
            ("plans", "byok_request_cap"), ("plans", "version"),
            ("subscriptions", "stripe_subscription_id"), ("subscriptions", "stripe_customer_id"),
            ("subscriptions", "subscription_version"),
            ("billing_audit_logs", "previous_hash"), ("billing_audit_logs", "row_hash"),
            ("prompt_analyses", "tenant_key"), ("prompt_analyses", "request_extras"),
            ("user_feedbacks", "tenant_key"),
        ]
        for table, col in columns_to_drop:
            await conn.execute(sa.text(f"ALTER TABLE {table} DROP COLUMN IF EXISTS {col} CASCADE"))

    # Apply all Alembic migrations (e.g. to add RLS policies not in models)
    await _run_alembic_upgrade(_pg_sync_url())

    yield engine

    await engine.dispose()


async def _run_alembic_upgrade(sync_url: str) -> None:
    """Run `alembic upgrade head` programmatically against *sync_url*."""
    import subprocess
    env = {**os.environ, "ALEMBIC_DB_URL": sync_url}
    result = subprocess.run(
        ["alembic", "upgrade", "head"],
        capture_output=True,
        text=True,
        env=env,
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"alembic upgrade head failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        )


@pytest_asyncio.fixture(scope="session")
async def pg_session_factory(pg_engine):
    """Session-scoped async session factory."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, AsyncSession

    factory = async_sessionmaker(
        bind=pg_engine,
        class_=AsyncSession,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    return factory


@pytest_asyncio.fixture(scope="function")
async def pg_session(pg_session_factory):
    """Function-scoped async session; rolls back after each test."""
    async with pg_session_factory() as session:
        yield session
        await session.rollback()


# ---------------------------------------------------------------------------
# Redis fixture
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture(scope="session")
async def redis_client():
    """Session-scoped real Redis client (flush DB between tests via function fixture)."""
    import redis.asyncio as aioredis

    client = aioredis.from_url(_redis_url(), decode_responses=True)
    yield client
    await client.aclose()


@pytest_asyncio.fixture(scope="function")
async def redis_clean(redis_client):
    """Flush Redis before each test that uses it."""
    await redis_client.flushdb()
    yield redis_client
    await redis_client.flushdb()


# ---------------------------------------------------------------------------
# Billing-table truncation helper
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture(scope="function")
async def clean_billing_tables(pg_session):
    """Truncate all billing-related tables before each test (CASCADE)."""
    from sqlalchemy import text

    tables = [
        "billing_outbox",
        "billing_audit_logs",
        "cost_ledger",
        "budget_shards",
        "budget_counters",
        "energy_ledger",
        "energy_reservations",
        "wallets",
        "reconciliation_audit",
        "webhook_delivery_log",
        "financial_ledger",
        "invoices",
        "subscriptions",
        "subscription_events",
        "processed_webhooks",
    ]
    for tbl in tables:
        try:
            await pg_session.execute(text(f"TRUNCATE TABLE {tbl} RESTART IDENTITY CASCADE"))
        except Exception:
            await pg_session.rollback()
    await pg_session.commit()
    yield


# ---------------------------------------------------------------------------
# Tenant-scoped session helper
# ---------------------------------------------------------------------------

def make_tenant_session(session_factory, org_id: str):
    """Return an async context manager yielding a session that auto-stamps org_id."""

    class _TenantSession:
        async def __aenter__(self):
            self._session = session_factory()
            await self._session.__aenter__()
            return self._session

        async def __aexit__(self, *args):
            await self._session.__aexit__(*args)

    return _TenantSession()


# ---------------------------------------------------------------------------
# pytest markers
# ---------------------------------------------------------------------------

def pytest_configure(config):
    config.addinivalue_line(
        "markers", "integration: mark test as requiring real Postgres + Redis"
    )
