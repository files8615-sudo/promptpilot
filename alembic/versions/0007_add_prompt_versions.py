"""Add PromptVersion model for deterministic execution tracking

Revision ID: 0007_add_prompt_versions
Revises: 0006_add_optimization_audit
Create Date: 2026-04-28
"""

from alembic import op
import sqlalchemy as sa


revision = "0007_add_prompt_versions"
down_revision = "0006_add_optimization_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "prompt_versions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("org_id", sa.Integer(), nullable=True),
        sa.Column("version_hash", sa.String(length=64), nullable=True),
        sa.Column("raw_prompt", sa.Text(), nullable=False),
        sa.Column("config_snapshot", sa.JSON(), nullable=False),
        sa.Column("best_prompt", sa.Text(), nullable=True),
        sa.Column("result_snapshot", sa.JSON(), nullable=True),
        sa.Column("model_name", sa.String(length=100), nullable=True),
        sa.Column("provider", sa.String(length=50), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("total_tokens", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.PrimaryKeyConstraint("id")
    )
    op.create_index(op.f("ix_prompt_versions_org_id"), "prompt_versions", ["org_id"], unique=False)
    op.create_index(op.f("ix_prompt_versions_version_hash"), "prompt_versions", ["version_hash"], unique=True)


def downgrade() -> None:
    op.drop_index(op.f("ix_prompt_versions_version_hash"), table_name="prompt_versions")
    op.drop_index(op.f("ix_prompt_versions_org_id"), table_name="prompt_versions")
    op.drop_table("prompt_versions")
