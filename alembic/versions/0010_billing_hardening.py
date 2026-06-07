"""Billing hardening: subscription_id FK + finalized_at on cost_ledger, unique active subscription constraint, data cleanup.

Revision ID: 0010
Revises: 0009_cost_ledger_request_idempotency
Create Date: 2026-05-02 00:00:00.000000

Financial-Grade Changes:
  1. Adds subscription_id FK column to cost_ledger (binds ledger -> exact subscription row)
  2. Adds finalized_at timestamp to cost_ledger (idempotent finalization guard)
  3. Cleans up duplicate active subscriptions (merges quota_used -> canonical row)
  4. Adds partial unique index on subscriptions(user_id, organization_id) WHERE active = TRUE
     (Postgres only; SQLite enforced at application layer)
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision = "0010_billing_hardening"
down_revision = "0009_cost_ledger_request_idempotency"
branch_labels = None
depends_on = None


def _is_postgres(connection) -> bool:
    return connection.dialect.name == "postgresql"


def upgrade() -> None:
    conn = op.get_bind()

    # ─── Step 1: Add new columns to cost_ledger ─────────────────────
    op.add_column(
        "cost_ledger",
        sa.Column("subscription_id", sa.Integer(), sa.ForeignKey("subscriptions.id"), nullable=True),
    )
    op.add_column(
        "cost_ledger",
        sa.Column("finalized_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_cost_ledger_subscription_id", "cost_ledger", ["subscription_id"])
    op.create_index("ix_cost_ledger_finalized_at", "cost_ledger", ["finalized_at"])

    # ─── Step 2: Back-fill finalized_at for already-finalized ledger rows ──
    # Any cost_ledger row with task_status != 'reserved' is considered finalized.
    conn.execute(text("""
        UPDATE cost_ledger
        SET finalized_at = created_at
        WHERE task_status != 'reserved'
          AND finalized_at IS NULL
    """))

    # ─── Step 3: Clean up duplicate active subscriptions ────────────
    # Detect groups with >1 active subscription per (user_id, organization_id).
    # For each group, keep the row with the highest id (most recent), merge quota_used.
    #
    # This is executed as raw SQL because it must run inside the migration transaction.

    if _is_postgres(conn):
        # Postgres: use CTE for clean merge + delete
        conn.execute(text("""
            WITH duplicates AS (
                SELECT user_id, organization_id, COUNT(*) as cnt,
                       MAX(id) as canonical_id,
                       SUM(quota_used) as total_quota
                FROM subscriptions
                WHERE active = TRUE
                GROUP BY user_id, organization_id
                HAVING COUNT(*) > 1
            )
            UPDATE subscriptions s
            SET quota_used = d.total_quota
            FROM duplicates d
            WHERE s.id = d.canonical_id
        """))

        conn.execute(text("""
            WITH duplicates AS (
                SELECT user_id, organization_id, MAX(id) as canonical_id
                FROM subscriptions
                WHERE active = TRUE
                GROUP BY user_id, organization_id
                HAVING COUNT(*) > 1
            )
            DELETE FROM subscriptions s
            USING duplicates d
            WHERE s.user_id = d.user_id
              AND COALESCE(s.organization_id, 0) = COALESCE(d.organization_id, 0)
              AND s.active = TRUE
              AND s.id != d.canonical_id
        """))
    else:
        # SQLite: use subqueries (no CTE-UPDATE support)
        # Step 3a: Find duplicate groups
        rows = conn.execute(text("""
            SELECT user_id, organization_id, MAX(id) as canonical_id, SUM(quota_used) as total_quota
            FROM subscriptions
            WHERE active = 1
            GROUP BY user_id, organization_id
            HAVING COUNT(*) > 1
        """)).fetchall()

        for row in rows:
            user_id, org_id, canonical_id, total_quota = row
            # Merge quota into canonical
            conn.execute(text("""
                UPDATE subscriptions SET quota_used = :total_quota WHERE id = :canonical_id
            """), {"total_quota": int(total_quota or 0), "canonical_id": canonical_id})

            # Delete non-canonical rows
            if org_id is None:
                conn.execute(text("""
                    DELETE FROM subscriptions
                    WHERE user_id = :user_id AND organization_id IS NULL
                      AND active = 1 AND id != :canonical_id
                """), {"user_id": user_id, "canonical_id": canonical_id})
            else:
                conn.execute(text("""
                    DELETE FROM subscriptions
                    WHERE user_id = :user_id AND organization_id = :org_id
                      AND active = 1 AND id != :canonical_id
                """), {"user_id": user_id, "org_id": org_id, "canonical_id": canonical_id})

    # ─── Step 4: Back-fill subscription_id on existing cost_ledger rows ──
    if _is_postgres(conn):
        conn.execute(text("""
            UPDATE cost_ledger cl
            SET subscription_id = s.id
            FROM subscriptions s
            WHERE cl.user_id = s.user_id
              AND COALESCE(cl.organization_id, 0) = COALESCE(s.organization_id, 0)
              AND s.active = TRUE
              AND cl.subscription_id IS NULL
        """))
    else:
        conn.execute(text("""
            UPDATE cost_ledger
            SET subscription_id = (
                SELECT s.id FROM subscriptions s
                WHERE s.user_id = cost_ledger.user_id
                  AND COALESCE(s.organization_id, 0) = COALESCE(cost_ledger.organization_id, 0)
                  AND s.active = 1
                LIMIT 1
            )
            WHERE subscription_id IS NULL
        """))

    # ─── Step 5: Add partial unique index (Postgres only) ───────────
    if _is_postgres(conn):
        op.execute(text("""
            CREATE UNIQUE INDEX IF NOT EXISTS uq_active_subscription_per_user_org
            ON subscriptions (user_id, COALESCE(organization_id, 0))
            WHERE active = TRUE
        """))


def downgrade() -> None:
    conn = op.get_bind()

    if _is_postgres(conn):
        op.execute(text("DROP INDEX IF EXISTS uq_active_subscription_per_user_org"))

    op.drop_index("ix_cost_ledger_finalized_at", table_name="cost_ledger")
    op.drop_index("ix_cost_ledger_subscription_id", table_name="cost_ledger")
    op.drop_column("cost_ledger", "finalized_at")
    op.drop_column("cost_ledger", "subscription_id")
