"""
Migration: Add Wallet OCC Version Column + Payment Gateway Tables

Revision ID: 0005_payment_gateway_tables
Revises: 0004_financial_ledger_indexes
Create Date: 2026-05-09

Changes:
  1. wallets.version        INTEGER NOT NULL DEFAULT 0  — OCC support
  2. wallets CHECK (cached_balance >= 0)                — never negative
  3. wallets CHECK (reserved_balance >= 0)
  4. payment_checkout_sessions table                    — tracks checkout intent
  5. processed_webhooks table                           — webhook deduplication
  6. payment_retry_queue table                          — retry tracking (fallback to DB)

Index strategy:
  - payment_checkout_sessions(idempotency_key) UNIQUE
  - processed_webhooks(provider, event_id) UNIQUE
  - payment_retry_queue(scheduled_at) for worker polling

Rollback: full down() reversal included.
"""

# ── Alembic migration ──────────────────────────────────────────────────────
# To run:  alembic upgrade 0005
# To roll back: alembic downgrade 0004

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


revision = "0005_payment_gateway_tables"
down_revision = "0004_financial_ledger_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── 1: Add version column to wallets ──────────────────────────────────
    op.add_column(
        "wallets",
        sa.Column("version", sa.Integer(), nullable=False, server_default="0"),
    )

    # ── 2: Add CHECK constraints (negative balance guard) ─────────────────
    op.create_check_constraint(
        "chk_wallets_cached_balance_nonneg",
        "wallets",
        "cached_balance >= 0",
    )
    op.create_check_constraint(
        "chk_wallets_reserved_balance_nonneg",
        "wallets",
        "reserved_balance >= 0",
    )

    # ── 3: payment_checkout_sessions ──────────────────────────────────────
    op.create_table(
        "payment_checkout_sessions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.String(64), nullable=False, index=True),
        sa.Column("org_id", sa.Integer(), nullable=True),
        sa.Column("provider", sa.String(32), nullable=False),           # razorpay | stripe
        sa.Column("plan_code", sa.String(64), nullable=False),
        sa.Column("amount", sa.Numeric(18, 4), nullable=False),
        sa.Column("currency", sa.String(8), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("idempotency_key", sa.String(128), nullable=False, unique=True),
        sa.Column("provider_order_id", sa.String(128), nullable=True, index=True),
        sa.Column("provider_session_id", sa.String(256), nullable=True),
        sa.Column("checkout_url", sa.Text(), nullable=True),
        sa.Column("country_code", sa.String(4), nullable=True),
        sa.Column("tax_breakdown", JSONB, nullable=True),
        sa.Column("metadata", JSONB, nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("NOW()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.text("NOW()"), onupdate=sa.text("NOW()"), nullable=False),
    )
    op.create_index(
        "ix_pcs_status_created",
        "payment_checkout_sessions",
        ["status", "created_at"],
    )

    # ── 4: processed_webhooks (replay protection) ─────────────────────────
    op.create_table(
        "processed_webhooks",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("event_id", sa.String(256), nullable=False),
        sa.Column("event_type", sa.String(128), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="completed"),
        sa.Column("processing_duration_ms", sa.Integer(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("processed_at", sa.DateTime(timezone=True),
                  server_default=sa.text("NOW()"), nullable=False),
    )
    op.create_unique_constraint(
        "uq_processed_webhooks_provider_event",
        "processed_webhooks",
        ["provider", "event_id"],
    )
    op.create_index(
        "ix_processed_webhooks_processed_at",
        "processed_webhooks",
        ["processed_at"],
    )

    # ── 5: payment_retry_queue (DB fallback when Redis unavailable) ───────
    op.create_table(
        "payment_retry_queue",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("payment_id", sa.String(256), nullable=False, index=True),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("user_id", sa.String(64), nullable=False),
        sa.Column("plan_code", sa.String(64), nullable=True),
        sa.Column("amount", sa.Numeric(18, 4), nullable=False),
        sa.Column("currency", sa.String(8), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_attempted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("NOW()"), nullable=False),
    )
    op.create_index(
        "ix_prq_status_scheduled",
        "payment_retry_queue",
        ["status", "scheduled_at"],
    )

    # ── 6: reconciliation_runs (audit trail for reconciliation jobs) ───────
    op.create_table(
        "reconciliation_runs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("run_at", sa.DateTime(timezone=True),
                  server_default=sa.text("NOW()"), nullable=False),
        sa.Column("lookback_days", sa.Integer(), nullable=False),
        sa.Column("total_checked", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("match_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("mismatch_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("missing_in_db", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("missing_in_gw", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("discrepancy_amount", sa.Numeric(18, 4),
                  nullable=False, server_default="0"),
        sa.Column("error_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(32), nullable=False, server_default="completed"),
        sa.Column("report_json", JSONB, nullable=True),
    )


def downgrade() -> None:
    op.drop_table("reconciliation_runs")
    op.drop_table("payment_retry_queue")
    op.drop_table("processed_webhooks")
    op.drop_table("payment_checkout_sessions")
    op.drop_constraint("chk_wallets_reserved_balance_nonneg", "wallets")
    op.drop_constraint("chk_wallets_cached_balance_nonneg", "wallets")
    op.drop_column("wallets", "version")
