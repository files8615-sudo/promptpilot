"""add org_id columns and postgres rls policies

Revision ID: 0003_add_org_id_rls
Revises: 0002_add_request_extras_to_prompt_analyses
Create Date: 2026-04-24
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "0003_add_org_id_rls"
down_revision = "0002_add_request_extras"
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


def _has_column(inspector, table_name: str, column_name: str) -> bool:
    return column_name in {col["name"] for col in inspector.get_columns(table_name)}


def _has_index(inspector, table_name: str, index_name: str) -> bool:
    return index_name in {idx["name"] for idx in inspector.get_indexes(table_name)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)

    for table_name in ORG_TABLES:
        if not _has_column(inspector, table_name, "org_id"):
            op.add_column(table_name, sa.Column("org_id", sa.Integer(), nullable=True))
        index_name = f"ix_{table_name}_org_id"
        if not _has_index(inspector, table_name, index_name):
            op.create_index(index_name, table_name, ["org_id"], unique=False)

    op.execute("UPDATE organizations SET org_id = id WHERE org_id IS NULL")
    op.execute("UPDATE workspaces SET org_id = organization_id WHERE org_id IS NULL")
    op.execute("UPDATE organization_members SET org_id = organization_id WHERE org_id IS NULL")
    op.execute("UPDATE subscriptions SET org_id = organization_id WHERE org_id IS NULL")
    op.execute("UPDATE usage_records SET org_id = organization_id WHERE org_id IS NULL")
    op.execute("UPDATE ab_experiments SET org_id = organization_id WHERE org_id IS NULL")
    op.execute(
        """
        UPDATE ab_experiment_runs AS runs
        SET org_id = experiments.org_id
        FROM ab_experiments AS experiments
        WHERE runs.experiment_id = experiments.id
          AND runs.org_id IS NULL
        """
    )
    op.execute("UPDATE audit_logs SET org_id = organization_id WHERE org_id IS NULL")

    dialect = bind.dialect.name
    if dialect != "postgresql":
        return

    for table_name in ORG_TABLES:
        policy_name = f"{table_name}_tenant_isolation"
        op.execute(f"ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"""
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1
                    FROM pg_policies
                    WHERE schemaname = current_schema()
                      AND tablename = '{table_name}'
                      AND policyname = '{policy_name}'
                ) THEN
                    EXECUTE $policy$
                        CREATE POLICY {policy_name} ON {table_name}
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
    inspector = inspect(bind)

    if bind.dialect.name == "postgresql":
        for table_name in ORG_TABLES:
            policy_name = f"{table_name}_tenant_isolation"
            op.execute(f"DROP POLICY IF EXISTS {policy_name} ON {table_name}")
            op.execute(f"ALTER TABLE {table_name} DISABLE ROW LEVEL SECURITY")

    for table_name in reversed(ORG_TABLES):
        index_name = f"ix_{table_name}_org_id"
        if _has_index(inspector, table_name, index_name):
            op.drop_index(index_name, table_name=table_name)
        if _has_column(inspector, table_name, "org_id"):
            op.drop_column(table_name, "org_id")
