"""Add feature_flags table for gradual rollout control.

Revision ID: 0019_feature_flags
Revises: 0018_invoices
Create Date: 2026-05-08 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = '0019_feature_flags'
down_revision = '0018_invoices'
branch_labels = None
depends_on = None


def upgrade():
    # Feature flags table for gradual rollout
    op.create_table(
        'feature_flags',
        sa.Column('id', sa.BigInteger, primary_key=True, nullable=False),
        sa.Column('name', sa.String(length=128), nullable=False),
        sa.Column('enabled', sa.Boolean, nullable=False, server_default='false'),
        sa.Column('rollout_percentage', sa.Integer, nullable=False, server_default='100'),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('updated_at', sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text('now()')),
    )
    
    # Unique constraint on flag name
    op.create_unique_constraint(
        'uq_feature_flags_name',
        'feature_flags',
        ['name'],
    )
    
    # Index for quick lookups
    op.create_index('ix_feature_flags_enabled', 'feature_flags', ['enabled'])


def downgrade():
    op.drop_index('ix_feature_flags_enabled', table_name='feature_flags')
    op.drop_constraint('uq_feature_flags_name', 'feature_flags', type_='unique')
    op.drop_table('feature_flags')
