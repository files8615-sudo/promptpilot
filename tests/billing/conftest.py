"""
tests/billing/conftest.py — Billing-suite specific fixtures.

Pulls session-level fixtures from conftest_integration.py and adds
billing-domain helpers (wallet seeding, ledger helpers, tenant sessions).
"""
from __future__ import annotations

import os
import sys
import pytest
import pytest_asyncio
from decimal import Decimal
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

# Re-export all session-level integration fixtures
from tests.conftest_integration import (  # noqa: F401
    pg_engine,
    pg_session_factory,
    pg_session,
    redis_client,
    redis_clean,
    clean_billing_tables,
)

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


# ---------------------------------------------------------------------------
# Wallet helpers
# ---------------------------------------------------------------------------

async def seed_wallet(
    session: AsyncSession,
    user_id: str,
    cached_balance: int = 1000,
    reserved_balance: int = 0,
) -> None:
    """Insert a wallet row. Idempotent via ON CONFLICT DO UPDATE."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    sql = text(
        """
        INSERT INTO wallets
            (user_id, cached_balance, reserved_balance, lifetime_purchased, version, created_at)
        VALUES
            (:user_id, :cached, :reserved, :cached, 0, :now)
        ON CONFLICT (user_id) DO UPDATE
            SET cached_balance = EXCLUDED.cached_balance,
                reserved_balance = EXCLUDED.reserved_balance
        """
    )
    await session.execute(sql, {
        "user_id": user_id,
        "cached": cached_balance,
        "reserved": reserved_balance,
        "now": now,
    })
    await session.commit()


async def seed_ledger_entry(
    session: AsyncSession,
    user_id: str,
    delta_points: int,
    reason: str = "purchase_credit",
    idempotency_key: str | None = None,
) -> None:
    """Insert a single energy_ledger row."""
    import uuid
    key = idempotency_key or str(uuid.uuid4())
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    sql = text(
        """
        INSERT INTO energy_ledger (user_id, delta_points, reason, idempotency_key, created_at)
        VALUES (:user_id, :delta, :reason, :key, :now)
        """
    )
    await session.execute(sql, {
        "user_id": user_id,
        "delta": delta_points,
        "reason": reason,
        "key": key,
        "now": now,
    })
    await session.commit()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def event_loop_policy():
    """Use default event loop policy for session-scoped async fixtures."""
    import asyncio
    import sys
    if sys.version_info >= (3, 12):
        # DefaultEventLoopPolicy deprecated in 3.12, removed in 3.16.
        # Return None to let pytest-asyncio use its own default policy.
        return None
    return asyncio.DefaultEventLoopPolicy()


@pytest_asyncio.fixture(scope="function")
async def billing_session(pg_session, clean_billing_tables):
    """Ready-to-use async session with all billing tables truncated."""
    yield pg_session


@pytest_asyncio.fixture(scope="function")
async def seeded_wallet(billing_session):
    """Billing session with a pre-seeded test wallet (1000 pts)."""
    user_id = "billing_test_user_001"
    await seed_wallet(billing_session, user_id, cached_balance=1000)
    await seed_ledger_entry(billing_session, user_id, delta_points=1000)
    return {"session": billing_session, "user_id": user_id, "balance": 1000}
