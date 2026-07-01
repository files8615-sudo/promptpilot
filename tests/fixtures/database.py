"""
tests/fixtures/database.py
==========================
Reusable async database fixtures for the test suite.

Replace scattered .db files and ad-hoc sqlite setup with these fixtures.
Each test gets a fully isolated in-memory SQLite database — no state bleeds
between tests, no WAL files left on disk.

Usage
-----
    from tests.fixtures.database import test_db, test_user, test_plan

    @pytest.mark.asyncio
    async def test_my_feature(test_db, test_user):
        # test_db is an AsyncSession with all tables created
        # test_user is a pre-inserted User row
        result = await my_service_function(test_db, test_user.id)
        assert result is not None
"""
from __future__ import annotations

import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from database.models import Base


@pytest_asyncio.fixture
async def test_engine():
    """In-memory SQLite engine — isolated per test, no files on disk."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        echo=False,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def test_db(test_engine):
    """
    AsyncSession bound to an isolated in-memory database.
    Automatically rolled back after each test for extra isolation.
    """
    session_factory = async_sessionmaker(
        test_engine, class_=AsyncSession, expire_on_commit=False
    )
    async with session_factory() as session:
        async with session.begin():
            yield session
            await session.rollback()


@pytest_asyncio.fixture
async def test_user(test_db):
    """
    Pre-inserted test user (plan=FREE, quota_used=0).
    Import and use in any test that needs an authenticated user context.
    """
    from database.models import User
    from datetime import datetime, timezone

    user = User(
        username="testuser",
        email="test@example.com",
        hashed_password="$2b$12$fakehashforfixturespurposesonly",
        plan="free",
        quota_used=0,
        quota_limit=50,
        is_active=True,
        created_at=datetime.now(timezone.utc),
    )
    test_db.add(user)
    await test_db.flush()
    return user


@pytest_asyncio.fixture
async def pro_user(test_db):
    """Pre-inserted Pro plan user (quota_limit=500)."""
    from database.models import User
    from datetime import datetime, timezone

    user = User(
        username="prouser",
        email="pro@example.com",
        hashed_password="$2b$12$fakehashforfixturespurposesonly",
        plan="pro",
        quota_used=0,
        quota_limit=500,
        is_active=True,
        created_at=datetime.now(timezone.utc),
    )
    test_db.add(user)
    await test_db.flush()
    return user
