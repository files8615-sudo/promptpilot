"""add cost ledger table for audit-proof economics

Revision ID: 0005_add_cost_ledger
Revises: 0004_tenant_isolation_hardening
Create Date: 2026-04-24
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "0005_add_cost_ledger"
down_revision = "0004_tenant_isolation_hardening"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = inspector.get_table_names()

    if "cost_ledger" not in tables:
        op.create_table(
            "cost_ledger",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column("request_id", sa.String(length=120), nullable=False),
            sa.Column("trace_id", sa.String(length=120), nullable=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id"), nullable=True),
            sa.Column("org_id", sa.Integer(), nullable=True),
            sa.Column("workflow_profile", sa.String(length=64), nullable=False, server_default="general"),
            sa.Column("task_status", sa.String(length=32), nullable=False, server_default="failed"),
            sa.Column("model_cost_usd", sa.Float(), nullable=False, server_default="0"),
            sa.Column("retry_cost_usd", sa.Float(), nullable=False, server_default="0"),
            sa.Column("evaluation_cost_usd", sa.Float(), nullable=False, server_default="0"),
            sa.Column("cache_miss_impact_usd", sa.Float(), nullable=False, server_default="0"),
            sa.Column("total_cost_usd", sa.Float(), nullable=False, server_default="0"),
            sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("fallback_used", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("cache_hit", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("failure_reason", sa.String(length=255), nullable=True),
            sa.Column("cost_breakdown", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_cost_ledger_request_id", "cost_ledger", ["request_id"], unique=False)
        op.create_index("ix_cost_ledger_trace_id", "cost_ledger", ["trace_id"], unique=False)
        op.create_index("ix_cost_ledger_user_id", "cost_ledger", ["user_id"], unique=False)
        op.create_index("ix_cost_ledger_organization_id", "cost_ledger", ["organization_id"], unique=False)
        op.create_index("ix_cost_ledger_org_id", "cost_ledger", ["org_id"], unique=False)
        op.create_index("ix_cost_ledger_workflow_profile", "cost_ledger", ["workflow_profile"], unique=False)
        op.create_index("ix_cost_ledger_task_status", "cost_ledger", ["task_status"], unique=False)
        op.create_index("ix_cost_ledger_created_at", "cost_ledger", ["created_at"], unique=False)
        op.create_index(
            "ix_cost_ledger_org_workflow_created",
            "cost_ledger",
            ["org_id", "workflow_profile", "created_at"],
            unique=False,
        )

        if bind.dialect.name == "postgresql":
            op.execute("ALTER TABLE cost_ledger ALTER COLUMN org_id SET NOT NULL")
            op.execute("ALTER TABLE cost_ledger ENABLE ROW LEVEL SECURITY")
            op.execute("ALTER TABLE cost_ledger FORCE ROW LEVEL SECURITY")
            op.execute(
                """
                DO $$
                BEGIN
                    IF NOT EXISTS (
                        SELECT 1
                        FROM pg_policies
                        WHERE schemaname = current_schema()
                          AND tablename = 'cost_ledger'
                          AND policyname = 'cost_ledger_tenant_isolation'
                    ) THEN
                        EXECUTE $policy$
                            CREATE POLICY cost_ledger_tenant_isolation ON cost_ledger
                            USING (
                                org_id IS NOT NULL
                                AND org_id = NULLIF(current_setting('app.current_org_id', true), '')::integer
                            )
                            WITH CHECK (
                                org_id IS NOT NULL
                                AND org_id = NULLIF(current_setting('app.current_org_id', true), '')::integer
                            )
                        $policy$;
                    END IF;
                END
                $$;
                """
            )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS cost_ledger_tenant_isolation ON cost_ledger")
        op.execute("ALTER TABLE cost_ledger NO FORCE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE cost_ledger DISABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE cost_ledger ALTER COLUMN org_id DROP NOT NULL")

    op.drop_index("ix_cost_ledger_org_workflow_created", table_name="cost_ledger")
    op.drop_index("ix_cost_ledger_created_at", table_name="cost_ledger")
    op.drop_index("ix_cost_ledger_task_status", table_name="cost_ledger")
    op.drop_index("ix_cost_ledger_workflow_profile", table_name="cost_ledger")
    op.drop_index("ix_cost_ledger_org_id", table_name="cost_ledger")
    op.drop_index("ix_cost_ledger_organization_id", table_name="cost_ledger")
    op.drop_index("ix_cost_ledger_user_id", table_name="cost_ledger")
    op.drop_index("ix_cost_ledger_trace_id", table_name="cost_ledger")
    op.drop_index("ix_cost_ledger_request_id", table_name="cost_ledger")
    op.drop_table("cost_ledger")
