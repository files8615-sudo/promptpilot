"""
add budget_counters table for atomic cost enforcement

Revision: add_budget_counters
"""

-- Budget counter table: one row per (org_id, period) for SELECT FOR UPDATE locking.
-- This replaces SUM(cost_ledger) with O(1) reads.

CREATE TABLE IF NOT EXISTS budget_counters (
    id SERIAL PRIMARY KEY,
    org_id VARCHAR(120) NOT NULL,
    period VARCHAR(7) NOT NULL,           -- "YYYY-MM"
    usage_usd DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    version_id INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMP DEFAULT NOW(),
    created_at TIMESTAMP DEFAULT NOW()
);

-- Unique constraint enables INSERT ... ON CONFLICT DO NOTHING
CREATE UNIQUE INDEX IF NOT EXISTS uq_budget_counter_org_period
    ON budget_counters (org_id, period);

-- Fast lookups
CREATE INDEX IF NOT EXISTS ix_budget_counters_org_id
    ON budget_counters (org_id);

CREATE INDEX IF NOT EXISTS ix_budget_counters_period
    ON budget_counters (period);
