"""
Memory System Migration Script
===============================
Run this script to create the `memory_entries` table in your database.

Usage (from project root):
    python migrations/create_memory_entries.py

This is a standalone async migration that:
  1. Connects to the DATABASE_URL from your .env / environment.
  2. Creates the `memory_entries` table if it doesn't already exist.
  3. Creates the composite indexes: ix_memory_entries_user_status, ix_memory_entries_org_quality.
  4. Is safe to run multiple times (uses CREATE TABLE IF NOT EXISTS semantics via SQLAlchemy's
     checkfirst=True).

For Alembic users:
  Generate a proper revision instead:
      alembic revision --autogenerate -m "add memory_entries table"
      alembic upgrade head
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys

# Allow running from the project root
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)


async def run_migration() -> None:
    logger.info("Starting memory_entries migration …")

    from database.models import Base, engine, MemoryEntry  # noqa: F401 -- import triggers model registration

    async with engine.begin() as conn:
        # checkfirst=True -> no-op if the table already exists
        await conn.run_sync(
            Base.metadata.create_all,
            tables=[MemoryEntry.__table__],
            checkfirst=True,
        )

    logger.info("✓ memory_entries table is ready.")

    # Verify the table exists by counting rows
    from sqlalchemy import select, func
    from database.models import AsyncSessionLocal, MemoryEntry as ME

    async with AsyncSessionLocal() as session:
        count = (await session.execute(select(func.count(ME.id)))).scalar()
        logger.info("  Row count: %d", count)

    await engine.dispose()
    logger.info("Migration complete.")


if __name__ == "__main__":
    asyncio.run(run_migration())
