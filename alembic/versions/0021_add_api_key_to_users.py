"""Add api_key column to users table.

Revision ID: 0021_add_api_key_to_users
Revises: 0020_add_user_provider_keys
Create Date: 2026-05-25 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = '0021_add_api_key_to_users'
down_revision = '0020_add_user_provider_keys'
branch_labels = None
depends_on = None

def upgrade() -> None:
    bind = op.get_bind()
    from sqlalchemy.engine.reflection import Inspector
    inspector = Inspector.from_engine(bind)
    columns = [c['name'] for c in inspector.get_columns('users')]
    if 'api_key' not in columns:
        op.add_column('users', sa.Column('api_key', sa.String(length=255), nullable=True))
        op.create_index('ix_users_api_key', 'users', ['api_key'], unique=True)

def downgrade() -> None:
    op.drop_index('ix_users_api_key', table_name='users')
    op.drop_column('users', 'api_key')
