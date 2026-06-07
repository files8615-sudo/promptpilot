"""Add user_provider_keys table.

Revision ID: 0020_add_user_provider_keys
Revises: 008fed7989e9
Create Date: 2026-05-25 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = '0020_add_user_provider_keys'
down_revision = '0011_oauth2_pkce_mfa_security'
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table(
        'user_provider_keys',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('provider_id', sa.String(length=50), nullable=False),
        sa.Column('encrypted_key', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_user_provider_keys_user_id', 'user_provider_keys', ['user_id'])
    op.create_unique_constraint('uq_user_provider_key', 'user_provider_keys', ['user_id', 'provider_id'])

def downgrade() -> None:
    op.drop_constraint('uq_user_provider_key', 'user_provider_keys', type_='unique')
    op.drop_index('ix_user_provider_keys_user_id', table_name='user_provider_keys')
    op.drop_table('user_provider_keys')
