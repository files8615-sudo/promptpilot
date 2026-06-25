"""add_enforcement_fields_to_plans

Revision ID: 2e5f8a1c9d3b
Revises: 1d3f0a0a68ba
Create Date: 2026-06-24 14:00:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '2e5f8a1c9d3b'
down_revision = '1d3f0a0a68ba'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Add enforcement fields to plans table (all nullable for backward compatibility)
    op.add_column('plans', sa.Column('managed_cost_ceiling_usd', sa.Numeric(precision=10, scale=4), nullable=True))
    op.add_column('plans', sa.Column('rate_limit_per_minute', sa.Integer(), nullable=True))
    op.add_column('plans', sa.Column('byok_request_cap', sa.Integer(), nullable=True))


def downgrade() -> None:
    # Remove enforcement fields from plans table
    op.drop_column('plans', 'byok_request_cap')
    op.drop_column('plans', 'rate_limit_per_minute')
    op.drop_column('plans', 'managed_cost_ceiling_usd')
