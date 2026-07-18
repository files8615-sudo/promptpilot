"""fix processed_webhooks missing columns

Adds payload, error_msg, created_at, updated_at columns to processed_webhooks
that exist in the SQLAlchemy model but were missing from the original migration.

Revision ID: 0024_fix_processed_webhooks
Revises: d7e2f3a1b8c9
Create Date: 2026-07-18
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0024_fix_processed_webhooks'
down_revision = 'd7e2f3a1b8c9'
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()

    # Check which columns already exist and only add the missing ones
    result = conn.execute(sa.text("""
        SELECT column_name 
        FROM information_schema.columns 
        WHERE table_name = 'processed_webhooks'
    """))
    existing_cols = {row[0] for row in result}

    if 'payload' not in existing_cols:
        op.add_column('processed_webhooks',
            sa.Column('payload', sa.JSON(), nullable=True))

    if 'error_msg' not in existing_cols:
        op.add_column('processed_webhooks',
            sa.Column('error_msg', sa.Text(), nullable=True))

    if 'created_at' not in existing_cols:
        op.add_column('processed_webhooks',
            sa.Column('created_at', sa.DateTime(), nullable=True,
                      server_default=sa.text('NOW()')))

    if 'updated_at' not in existing_cols:
        op.add_column('processed_webhooks',
            sa.Column('updated_at', sa.DateTime(), nullable=True,
                      server_default=sa.text('NOW()')))

    # Rename error_detail -> error_msg if old column exists but new one doesn't
    # (handles case where DB has old migration schema)
    result2 = conn.execute(sa.text("""
        SELECT column_name 
        FROM information_schema.columns 
        WHERE table_name = 'processed_webhooks'
    """))
    cols_after = {row[0] for row in result2}

    if 'status' not in cols_after:
        op.add_column('processed_webhooks',
            sa.Column('status', sa.String(50), nullable=True,
                      server_default='processing'))


def downgrade() -> None:
    # Only drop columns we added (check existence first)
    conn = op.get_bind()
    result = conn.execute(sa.text("""
        SELECT column_name 
        FROM information_schema.columns 
        WHERE table_name = 'processed_webhooks'
    """))
    existing_cols = {row[0] for row in result}

    for col in ['payload', 'error_msg', 'created_at', 'updated_at']:
        if col in existing_cols:
            op.drop_column('processed_webhooks', col)
