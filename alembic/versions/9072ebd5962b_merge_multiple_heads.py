"""Merge multiple heads

Revision ID: 9072ebd5962b
Revises: 0022_p13p14p15, a1b2c3d4e5f6
Create Date: 2026-06-08 14:34:56.067033
"""
from alembic import op
import sqlalchemy as sa

revision = '9072ebd5962b'
down_revision = ('0022_p13p14p15', 'a1b2c3d4e5f6')
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
