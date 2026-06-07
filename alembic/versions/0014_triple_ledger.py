"""
Alembic migration: 0014_triple_ledger

Adds 8 new enterprise billing tables:
  - financial_ledger
  - energy_ledger
  - usage_events
  - wallets
  - energy_reservations
  - risk_assessments
  - org_billing_configs
  - invoice_sequences

ADDITIVE ONLY — does NOT drop or alter any existing tables.
Existing CostLedger, BillingLedger data is preserved.
"""
from alembic import op
import sqlalchemy as sa

revision = "0014_triple_ledger"
down_revision = "0013"  # update to your actual latest revision
branch_labels = None
depends_on = None


def upgrade() -> None:

    # ── financial_ledger ─────────────────────────────────────────
    op.create_table(
        "financial_ledger",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.String(255), nullable=False),
        sa.Column("org_id", sa.Integer, nullable=True),
        sa.Column("transaction_type", sa.String(32), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False, server_default="INR"),
        sa.Column("gross_amount", sa.Numeric(14, 4), nullable=False),
        sa.Column("gateway_fee", sa.Numeric(14, 4), nullable=False, server_default="0"),
        sa.Column("net_amount", sa.Numeric(14, 4), nullable=False),
        sa.Column("tax_rate", sa.Numeric(6, 4), nullable=False, server_default="0"),
        sa.Column("tax_amount", sa.Numeric(14, 4), nullable=False, server_default="0"),
        sa.Column("tax_type", sa.String(16), nullable=True),
        sa.Column("hsn_sac_code", sa.String(10), nullable=True, server_default="998314"),
        sa.Column("tax_country", sa.String(2), nullable=True),
        sa.Column("tax_region", sa.String(64), nullable=True),
        sa.Column("customer_gstin", sa.String(20), nullable=True),
        sa.Column("invoice_number", sa.String(32), nullable=True),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("provider_payment_id", sa.String(128), nullable=True),
        sa.Column("provider_metadata", sa.JSON, nullable=True),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime, server_default=sa.func.now()),
        sa.Column("created_by", sa.String(128), nullable=True),
        sa.UniqueConstraint("provider", "provider_payment_id",
                            name="uq_financial_ledger_provider_payment"),
        sa.UniqueConstraint("invoice_number", name="uq_financial_invoice_number"),
        sa.CheckConstraint("gross_amount >= 0", name="chk_financial_gross_non_negative"),
    )
    op.create_index("idx_financial_ledger_user_created", "financial_ledger", ["user_id", "created_at"])
    op.create_index("idx_financial_ledger_org_type", "financial_ledger", ["org_id", "transaction_type"])

    # ── energy_ledger ─────────────────────────────────────────────
    op.create_table(
        "energy_ledger",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.String(255), nullable=False),
        sa.Column("org_id", sa.Integer, nullable=True),
        sa.Column("delta_points", sa.Numeric(18, 6), nullable=False),
        sa.Column("reason", sa.String(64), nullable=False),
        sa.Column("description", sa.String(255), nullable=True),
        sa.Column("related_request_id", sa.String(128), nullable=True),
        sa.Column("related_financial_id", sa.Integer,
                  sa.ForeignKey("financial_ledger.id", ondelete="SET NULL"), nullable=True),
        sa.Column("reservation_id", sa.Integer, nullable=True),
        sa.Column("idempotency_key", sa.String(255), nullable=False),
        sa.Column("balance_after", sa.Numeric(18, 6), nullable=True),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
        sa.UniqueConstraint("idempotency_key", name="uq_energy_ledger_idempotency"),
    )
    op.create_index("idx_energy_ledger_user_created", "energy_ledger", ["user_id", "created_at"])
    op.create_index("idx_energy_ledger_reason", "energy_ledger", ["reason"])
    op.create_index("idx_energy_ledger_request", "energy_ledger", ["related_request_id"])

    # ── usage_events ──────────────────────────────────────────────
    op.create_table(
        "usage_events",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("request_id", sa.String(128), nullable=False),
        sa.Column("user_id", sa.String(255), nullable=False),
        sa.Column("org_id", sa.Integer, nullable=True),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("route_tier", sa.String(16), nullable=True),
        sa.Column("route_strategy", sa.String(64), nullable=True),
        sa.Column("cache_layer_hit", sa.String(32), nullable=True),
        sa.Column("input_tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("cached_tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("total_tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("estimated_cost_usd", sa.Numeric(14, 8), nullable=False, server_default="0"),
        sa.Column("energy_points_used", sa.Numeric(18, 6), nullable=True),
        sa.Column("latency_ms", sa.Integer, nullable=True),
        sa.Column("ttfb_ms", sa.Integer, nullable=True),
        sa.Column("stream_complete", sa.Boolean, nullable=False, server_default="true"),
        sa.Column("risk_score", sa.Integer, nullable=True),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
        sa.UniqueConstraint("request_id", name="uq_usage_event_request"),
    )
    op.create_index("idx_usage_event_user_created", "usage_events", ["user_id", "created_at"])
    op.create_index("idx_usage_event_model", "usage_events", ["model", "provider"])

    # ── wallets ───────────────────────────────────────────────────
    op.create_table(
        "wallets",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.String(255), nullable=False),
        sa.Column("org_id", sa.Integer, nullable=True),
        sa.Column("cached_balance", sa.Numeric(18, 6), nullable=False, server_default="0"),
        sa.Column("reserved_balance", sa.Numeric(18, 6), nullable=False, server_default="0"),
        sa.Column("lifetime_purchased", sa.Numeric(18, 6), nullable=False, server_default="0"),
        sa.Column("last_reconciled_at", sa.DateTime, nullable=True),
        sa.Column("reconciliation_delta", sa.Numeric(18, 6), nullable=True),
        sa.Column("version", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime, server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", name="uq_wallet_user"),
        sa.CheckConstraint("cached_balance >= 0", name="chk_wallet_balance_non_negative"),
        sa.CheckConstraint("reserved_balance >= 0", name="chk_wallet_reserved_non_negative"),
    )
    op.create_index("idx_wallet_org", "wallets", ["org_id"])

    # ── energy_reservations ───────────────────────────────────────
    op.create_table(
        "energy_reservations",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.String(255), nullable=False),
        sa.Column("org_id", sa.Integer, nullable=True),
        sa.Column("request_id", sa.String(128), nullable=False),
        sa.Column("estimated_points", sa.Numeric(18, 6), nullable=False),
        sa.Column("actual_points", sa.Numeric(18, 6), nullable=True),
        sa.Column("released_points", sa.Numeric(18, 6), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
        sa.Column("finalized_at", sa.DateTime, nullable=True),
        sa.Column("expires_at", sa.DateTime, nullable=False),
        sa.UniqueConstraint("request_id", name="uq_energy_reservation_request"),
        sa.CheckConstraint("estimated_points > 0", name="chk_reservation_positive"),
    )
    op.create_index("idx_reservation_user_status", "energy_reservations", ["user_id", "status"])
    op.create_index("idx_reservation_expires", "energy_reservations", ["expires_at", "status"])

    # ── risk_assessments ──────────────────────────────────────────
    op.create_table(
        "risk_assessments",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.String(255), nullable=False),
        sa.Column("request_id", sa.String(128), nullable=True),
        sa.Column("risk_score", sa.Integer, nullable=False),
        sa.Column("risk_factors", sa.JSON, nullable=True),
        sa.Column("action_taken", sa.String(32), nullable=False),
        sa.Column("ip_address", sa.String(64), nullable=True),
        sa.Column("device_hash", sa.String(128), nullable=True),
        sa.Column("token_velocity", sa.Integer, nullable=True),
        sa.Column("hourly_requests", sa.Integer, nullable=True),
        sa.Column("geo_switching_count", sa.Integer, nullable=True),
        sa.Column("payment_failure_rate", sa.Numeric(5, 4), nullable=True),
        sa.Column("account_age_days", sa.Integer, nullable=True),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
        sa.CheckConstraint("risk_score >= 0 AND risk_score <= 100", name="chk_risk_score_range"),
    )
    op.create_index("idx_risk_user_created", "risk_assessments", ["user_id", "created_at"])
    op.create_index("idx_risk_score", "risk_assessments", ["risk_score"])

    # ── org_billing_configs ───────────────────────────────────────
    op.create_table(
        "org_billing_configs",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("org_id", sa.Integer, nullable=False),
        sa.Column("billing_model", sa.String(16), nullable=False, server_default="flat"),
        sa.Column("seat_count", sa.Integer, nullable=False, server_default="1"),
        sa.Column("shared_pool_points", sa.Numeric(18, 6), nullable=False, server_default="0"),
        sa.Column("energy_per_seat", sa.Numeric(18, 6), nullable=False, server_default="0"),
        sa.Column("overage_enabled", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("overage_rate_per_1k", sa.Numeric(10, 4), nullable=True),
        sa.Column("overage_cap_points", sa.Numeric(18, 6), nullable=True),
        sa.Column("billing_contact_email", sa.String(255), nullable=True),
        sa.Column("po_number", sa.String(128), nullable=True),
        sa.Column("billing_cycle_day", sa.Integer, nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime, server_default=sa.func.now()),
        sa.UniqueConstraint("org_id", name="uq_org_billing_config"),
        sa.CheckConstraint("seat_count >= 1", name="chk_org_billing_seat_positive"),
    )

    # ── invoice_sequences ─────────────────────────────────────────
    op.create_table(
        "invoice_sequences",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("prefix", sa.String(16), nullable=False),
        sa.Column("next_seq", sa.Integer, nullable=False, server_default="1"),
        sa.Column("updated_at", sa.DateTime, server_default=sa.func.now()),
        sa.UniqueConstraint("prefix", name="uq_invoice_sequence_prefix"),
    )


def downgrade() -> None:
    op.drop_table("invoice_sequences")
    op.drop_table("org_billing_configs")
    op.drop_table("risk_assessments")
    op.drop_table("energy_reservations")
    op.drop_table("wallets")
    op.drop_table("usage_events")
    op.drop_table("energy_ledger")
    op.drop_table("financial_ledger")
