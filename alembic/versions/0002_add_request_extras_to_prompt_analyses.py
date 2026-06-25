"""add request_extras json to prompt_analyses

Revision ID: 0002_add_request_extras
Revises: 0001_add_tenant_key_columns
Create Date: 2026-04-10
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "0002_add_request_extras"
down_revision = "0001_add_tenant_key_columns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    if inspector.has_table("prompt_analyses"):
        pa_cols = {col["name"] for col in inspector.get_columns("prompt_analyses")}

        if "request_extras" not in pa_cols:
            op.add_column("prompt_analyses", sa.Column("request_extras", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("prompt_analyses", "request_extras")
