"""tenant isolation hardening with forced rls

Revision ID: 0004_tenant_isolation_hardening
Revises: 0003_add_org_id_rls
Create Date: 2026-04-24
"""

from __future__ import annotations

from alembic import op


revision = "0004_tenant_isolation_hardening"
down_revision = "0003_add_org_id_rls"
branch_labels = None
depends_on = None


ORG_TABLES = (
    "organizations",
    "workspaces",
    "organization_members",
    "prompt_analyses",
    "user_feedbacks",
    "subscriptions",
    "usage_records",
    "ab_experiments",
    "ab_experiment_runs",
    "audit_logs",
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    for table_name in ORG_TABLES:
        op.execute(
            f"""
            ALTER TABLE {table_name}
            ALTER COLUMN org_id SET NOT NULL
            """
        )
        op.execute(f"ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table_name} FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    for table_name in reversed(ORG_TABLES):
        op.execute(f"ALTER TABLE {table_name} NO FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            ALTER TABLE {table_name}
            ALTER COLUMN org_id DROP NOT NULL
            """
        )
