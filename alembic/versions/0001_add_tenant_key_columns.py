"""add tenant key columns

Revision ID: 0001_add_tenant_key_columns
Revises:
Create Date: 2026-04-08
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "0001_add_tenant_key_columns"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)

    try:
        pa_cols = {col["name"] for col in inspector.get_columns("prompt_analyses")}
        pa_indexes = {idx["name"] for idx in inspector.get_indexes("prompt_analyses")}
        
        if "tenant_key" not in pa_cols:
            op.add_column("prompt_analyses", sa.Column("tenant_key", sa.String(length=100), nullable=True))
        if "ix_prompt_analyses_tenant_key" not in pa_indexes:
            op.create_index("ix_prompt_analyses_tenant_key", "prompt_analyses", ["tenant_key"], unique=False)
    except sa.exc.NoSuchTableError:
        pass

    try:
        uf_cols = {col["name"] for col in inspector.get_columns("user_feedbacks")}
        uf_indexes = {idx["name"] for idx in inspector.get_indexes("user_feedbacks")}

        if "tenant_key" not in uf_cols:
            op.add_column("user_feedbacks", sa.Column("tenant_key", sa.String(length=100), nullable=True))
        if "ix_user_feedbacks_tenant_key" not in uf_indexes:
            op.create_index("ix_user_feedbacks_tenant_key", "user_feedbacks", ["tenant_key"], unique=False)
    except sa.exc.NoSuchTableError:
        pass


def downgrade() -> None:
    op.drop_index("ix_user_feedbacks_tenant_key", table_name="user_feedbacks")
    op.drop_index("ix_prompt_analyses_tenant_key", table_name="prompt_analyses")
    op.drop_column("user_feedbacks", "tenant_key")
    op.drop_column("prompt_analyses", "tenant_key")
