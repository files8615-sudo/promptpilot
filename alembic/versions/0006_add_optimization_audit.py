"""add optimization audit table for dynamic optimization triggers

Revision ID: 0006_add_optimization_audit
Revises: 0005_add_cost_ledger
Create Date: 2026-04-28
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0006_add_optimization_audit"
down_revision = "0005_add_cost_ledger"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "optimization_audit",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("request_id", sa.String(length=120), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("org_id", sa.Integer(), nullable=True),
        sa.Column("action", sa.String(length=80), nullable=False),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_optimization_audit_request_id", "optimization_audit", ["request_id"], unique=False)
    op.create_index("ix_optimization_audit_tenant_id", "optimization_audit", ["tenant_id"], unique=False)
    op.create_index("ix_optimization_audit_user_id", "optimization_audit", ["user_id"], unique=False)
    op.create_index("ix_optimization_audit_org_id", "optimization_audit", ["org_id"], unique=False)
    op.create_index("ix_optimization_audit_created_at", "optimization_audit", ["created_at"], unique=False)

    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    op.execute("ALTER TABLE optimization_audit ALTER COLUMN org_id SET NOT NULL")
    op.execute("ALTER TABLE optimization_audit ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE optimization_audit FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                FROM pg_policies
                WHERE schemaname = current_schema()
                  AND tablename = 'optimization_audit'
                  AND policyname = 'optimization_audit_org_isolation'
            ) THEN
                EXECUTE $policy$
                    CREATE POLICY optimization_audit_org_isolation ON optimization_audit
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
        op.execute("DROP POLICY IF EXISTS optimization_audit_org_isolation ON optimization_audit")
        op.execute("ALTER TABLE optimization_audit NO FORCE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE optimization_audit DISABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE optimization_audit ALTER COLUMN org_id DROP NOT NULL")

    op.drop_index("ix_optimization_audit_created_at", table_name="optimization_audit")
    op.drop_index("ix_optimization_audit_org_id", table_name="optimization_audit")
    op.drop_index("ix_optimization_audit_user_id", table_name="optimization_audit")
    op.drop_index("ix_optimization_audit_tenant_id", table_name="optimization_audit")
    op.drop_index("ix_optimization_audit_request_id", table_name="optimization_audit")
    op.drop_table("optimization_audit")
