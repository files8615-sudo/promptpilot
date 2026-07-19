"""Merge multiple heads (0024_fix_processed_webhooks, 2e5f8a1c9d3b, privacy_hardening_001)

Revision ID: 0025_merge_three_heads
Revises: 0024_fix_processed_webhooks, 2e5f8a1c9d3b, privacy_hardening_001
Create Date: 2026-07-19
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '0025_merge_three_heads'
down_revision = ('0024_fix_processed_webhooks', '2e5f8a1c9d3b', 'privacy_hardening_001')
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
