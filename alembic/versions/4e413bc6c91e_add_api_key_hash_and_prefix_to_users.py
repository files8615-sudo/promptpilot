"""add_api_key_hash_and_prefix_to_users

Revision ID: 4e413bc6c91e
Revises: 0021_add_api_key_to_users
Create Date: 2026-05-27 14:03:33.849531
"""
from alembic import op
import sqlalchemy as sa

revision = '4e413bc6c91e'
down_revision = '0021_add_api_key_to_users'
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    def _col_exists(table, col):
        if table not in existing_tables:
            return False
        return any(c["name"] == col for c in inspector.get_columns(table))

    def _idx_exists(idx, table):
        if table not in existing_tables:
            return False
        return any(i["name"] == idx for i in inspector.get_indexes(table))

    # ── feature_flags ─────────────────────────────────────────────────────
    if "feature_flags" not in existing_tables:
        op.create_table("feature_flags",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("name", sa.String(length=128), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False),
            sa.Column("rollout_percentage", sa.Integer(), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("name", name="uq_feature_flags_name"),
        )
    if not _idx_exists("ix_feature_flags_enabled", "feature_flags"):
        op.create_index("ix_feature_flags_enabled", "feature_flags", ["enabled"], unique=False)

    # ── invoices ──────────────────────────────────────────────────────────
    if "invoices" not in existing_tables:
        op.create_table("invoices",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("org_id", sa.String(length=128), nullable=False),
            sa.Column("invoice_number", sa.String(length=32), nullable=False),
            sa.Column("currency", sa.String(length=3), nullable=False),
            sa.Column("gross_amount", sa.Numeric(precision=18, scale=2), nullable=False),
            sa.Column("tax_rate", sa.Numeric(precision=5, scale=4), nullable=False),
            sa.Column("tax_amount", sa.Numeric(precision=18, scale=2), nullable=False),
            sa.Column("tax_type", sa.String(length=32), nullable=False),
            sa.Column("hsn_sac_code", sa.String(length=12), nullable=False),
            sa.Column("net_amount", sa.Numeric(precision=18, scale=2), nullable=False),
            sa.Column("status", sa.String(length=32), nullable=False),
            sa.Column("pdf_url", sa.String(length=512), nullable=True),
            sa.Column("generated_at", sa.DateTime(), nullable=False),
            sa.Column("paid_at", sa.DateTime(), nullable=True),
            sa.Column("due_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("invoice_number", name="uq_invoices_invoice_number"),
        )
    if not _idx_exists("ix_invoices_org_id", "invoices"):
        op.create_index(op.f("ix_invoices_org_id"), "invoices", ["org_id"], unique=False)
    if not _idx_exists("ix_invoices_paid_at", "invoices"):
        op.create_index("ix_invoices_paid_at", "invoices", ["paid_at"], unique=False)
    if not _idx_exists("ix_invoices_status", "invoices"):
        op.create_index("ix_invoices_status", "invoices", ["status", "generated_at"], unique=False)

    # ── reconciliation_audit ──────────────────────────────────────────────
    if "reconciliation_audit" not in existing_tables:
        op.create_table("reconciliation_audit",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("user_id", sa.String(length=128), nullable=False),
            sa.Column("wallet_cached_balance", sa.BigInteger(), nullable=False),
            sa.Column("energy_ledger_sum", sa.BigInteger(), nullable=False),
            sa.Column("reserved_balance", sa.BigInteger(), nullable=False),
            sa.Column("drift", sa.BigInteger(), nullable=False),
            sa.Column("is_drifted", sa.Boolean(), nullable=False),
            sa.Column("checked_at", sa.DateTime(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
    if not _idx_exists("ix_reconciliation_audit_checked_at", "reconciliation_audit"):
        op.create_index("ix_reconciliation_audit_checked_at", "reconciliation_audit", ["checked_at"], unique=False)
    if not _idx_exists("ix_reconciliation_audit_is_drifted", "reconciliation_audit"):
        op.create_index("ix_reconciliation_audit_is_drifted", "reconciliation_audit", ["is_drifted", "checked_at"], unique=False)
    if not _idx_exists("ix_reconciliation_audit_user_id", "reconciliation_audit"):
        op.create_index("ix_reconciliation_audit_user_id", "reconciliation_audit", ["user_id"], unique=False)

    # ── webhook_delivery_log ──────────────────────────────────────────────
    if "webhook_delivery_log" not in existing_tables:
        op.create_table("webhook_delivery_log",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("provider", sa.String(length=32), nullable=False),
            sa.Column("webhook_id", sa.String(length=128), nullable=False),
            sa.Column("event_type", sa.String(length=128), nullable=False),
            sa.Column("payload_hash", sa.String(length=64), nullable=True),
            sa.Column("signature_valid", sa.Boolean(), nullable=False),
            sa.Column("status_code", sa.Integer(), nullable=False),
            sa.Column("delivery_count", sa.Integer(), nullable=False),
            sa.Column("delivered_at", sa.DateTime(), nullable=False),
            sa.Column("last_delivered_at", sa.DateTime(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("provider", "webhook_id", name="uq_webhook_delivery_provider_id"),
        )
    if not _idx_exists("ix_webhook_delivery_delivered_at", "webhook_delivery_log"):
        op.create_index("ix_webhook_delivery_delivered_at", "webhook_delivery_log", ["delivered_at"], unique=False)
    if not _idx_exists("ix_webhook_delivery_provider", "webhook_delivery_log"):
        op.create_index("ix_webhook_delivery_provider", "webhook_delivery_log", ["provider", "delivered_at"], unique=False)

    # ── optimization_audit_logs ───────────────────────────────────────────
    if "optimization_audit_logs" not in existing_tables:
        op.create_table("optimization_audit_logs",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=True),
            sa.Column("prompt_hash", sa.String(length=64), nullable=False),
            sa.Column("optimizer_variant", sa.String(length=120), nullable=True),
            sa.Column("routing_choice", sa.String(length=120), nullable=True),
            sa.Column("output_evaluation_hash", sa.String(length=64), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("org_id", sa.Integer(), nullable=True),
            sa.Column("tenant_id", sa.String(length=36), nullable=True),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
            sa.PrimaryKeyConstraint("id"),
        )
    for idx_name, cols in [
        ("ix_optimization_audit_logs_created_at", ["created_at"]),
        ("ix_optimization_audit_logs_id", ["id"]),
        ("ix_optimization_audit_logs_org_id", ["org_id"]),
        ("ix_optimization_audit_logs_prompt_hash", ["prompt_hash"]),
        ("ix_optimization_audit_logs_tenant_id", ["tenant_id"]),
        ("ix_optimization_audit_logs_user_id", ["user_id"]),
    ]:
        if not _idx_exists(idx_name, "optimization_audit_logs"):
            op.create_index(op.f(idx_name), "optimization_audit_logs", cols, unique=False)

    # ── user_provider_keys ────────────────────────────────────────────────
    if "user_provider_keys" not in existing_tables:
        op.create_table("user_provider_keys",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("provider_id", sa.String(length=50), nullable=False),
            sa.Column("encrypted_key", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("user_id", "provider_id", name="uq_user_provider_key"),
        )
    if not _idx_exists("ix_user_provider_keys_user_id", "user_provider_keys"):
        op.create_index(op.f("ix_user_provider_keys_user_id"), "user_provider_keys", ["user_id"], unique=False)

    # ── workspace_memory ──────────────────────────────────────────────────
    if "workspace_memory" not in existing_tables:
        op.create_table("workspace_memory",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("workspace_id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=True),
            sa.Column("key", sa.String(length=150), nullable=False),
            sa.Column("value", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
            sa.Column("org_id", sa.Integer(), nullable=True),
            sa.Column("tenant_id", sa.String(length=36), nullable=True),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
            sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("workspace_id", "key", name="uq_workspace_memory_key"),
        )
    for idx_name, cols in [
        ("ix_workspace_memory_org_id", ["org_id"]),
        ("ix_workspace_memory_tenant_id", ["tenant_id"]),
        ("ix_workspace_memory_user_id", ["user_id"]),
        ("ix_workspace_memory_workspace_id", ["workspace_id"]),
    ]:
        if not _idx_exists(idx_name, "workspace_memory"):
            op.create_index(op.f(idx_name), "workspace_memory", cols, unique=False)

    # ── users: new columns ────────────────────────────────────────────────
    for col_name, col_def in [
        ("consent_tos",         sa.Column("consent_tos",         sa.Boolean(), nullable=True)),
        ("consent_timestamp",   sa.Column("consent_timestamp",   sa.DateTime(), nullable=True)),
        ("prompt_cache_opt_in", sa.Column("prompt_cache_opt_in", sa.Boolean(), nullable=True)),
        ("encrypted_dek",       sa.Column("encrypted_dek",       sa.Text(), nullable=True)),
        ("api_key_hash",        sa.Column("api_key_hash",        sa.String(length=64), nullable=True)),
        ("api_key_prefix",      sa.Column("api_key_prefix",      sa.String(length=12), nullable=True)),
    ]:
        if not _col_exists("users", col_name):
            op.add_column("users", col_def)

    if not _idx_exists("ix_users_api_key_hash", "users"):
        op.create_index(op.f("ix_users_api_key_hash"), "users", ["api_key_hash"], unique=True)
    if not _idx_exists("ix_users_api_key_prefix", "users"):
        op.create_index(op.f("ix_users_api_key_prefix"), "users", ["api_key_prefix"], unique=False)
    # ### end Alembic commands ###


def downgrade() -> None:
    # Only drop what this migration added to users; table drops are manual
    op.drop_index(op.f("ix_users_api_key_prefix"), table_name="users")
    op.drop_index(op.f("ix_users_api_key_hash"), table_name="users")
    op.drop_column("users", "api_key_prefix")
    op.drop_column("users", "api_key_hash")
    op.drop_column("users", "encrypted_dek")
    op.drop_column("users", "prompt_cache_opt_in")
    op.drop_column("users", "consent_timestamp")
    op.drop_column("users", "consent_tos")
