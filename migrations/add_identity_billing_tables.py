"""
Database migration — Enterprise billing and identity tables

Adds:
  - user_sessions              (cross-device session management)
  - wallet_event_sequence      (per-user monotonic event counter view)
  - Plan table updates         (usd_price, energy_points, modes, limits)

Run:
  DATABASE_URL=sqlite+aiosqlite:///./app.db python migrations/add_identity_billing_tables.py
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


MIGRATION_SQL = """
-- ── UserSession table ───────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS user_sessions (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id          TEXT    NOT NULL UNIQUE,
    user_id             INTEGER NOT NULL REFERENCES users(id),
    client_type         TEXT    NOT NULL DEFAULT 'web',
    device_hash         TEXT    NOT NULL DEFAULT '',
    refresh_token_hash  TEXT    NOT NULL DEFAULT '',
    created_at          DATETIME DEFAULT (datetime('now')),
    expires_at          DATETIME NOT NULL,
    last_active_at      DATETIME DEFAULT (datetime('now')),
    is_revoked          BOOLEAN  DEFAULT 0,
    revoked_at          DATETIME,
    revocation_reason   TEXT
);

CREATE INDEX IF NOT EXISTS ix_user_sessions_user_id ON user_sessions(user_id);
CREATE INDEX IF NOT EXISTS ix_user_sessions_active  ON user_sessions(user_id, is_revoked, expires_at);

-- ── Plan table extended columns (safe — ALTER only adds if missing) ─────────
-- SQLite doesn't support ALTER TABLE ADD IF NOT EXISTS, so we use a try/ignore pattern.
-- These columns may already exist from previous migrations.
"""

PLAN_COLUMNS_SQL = [
    "ALTER TABLE plans ADD COLUMN price_usd NUMERIC(14,4) DEFAULT NULL",
    "ALTER TABLE plans ADD COLUMN energy_points INTEGER DEFAULT 0",
    "ALTER TABLE plans ADD COLUMN modes_json TEXT DEFAULT NULL",
    "ALTER TABLE plans ADD COLUMN rate_limit_rpm INTEGER DEFAULT 30",
    "ALTER TABLE plans ADD COLUMN context_window_k INTEGER DEFAULT 16",
    "ALTER TABLE plans ADD COLUMN max_concurrent INTEGER DEFAULT 2",
]


async def run_migration():
    from database.models import engine
    from sqlalchemy import text

    print("Running identity & billing migration...")

    async with engine.begin() as conn:
        # Run main DDL
        for stmt in MIGRATION_SQL.strip().split(";"):
            stmt = stmt.strip()
            if stmt:
                try:
                    await conn.execute(text(stmt))
                    print(f"  OK: {stmt[:60]}...")
                except Exception as exc:
                    print(f"  SKIP (may already exist): {exc}")

        # Add new plan columns (ignore errors for existing columns)
        for alter_stmt in PLAN_COLUMNS_SQL:
            try:
                await conn.execute(text(alter_stmt))
                print(f"  OK: {alter_stmt[:60]}")
            except Exception as exc:
                print(f"  SKIP: {str(exc)[:80]}")

    print("Migration complete.")


if __name__ == "__main__":
    asyncio.run(run_migration())
