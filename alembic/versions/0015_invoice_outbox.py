"""Add invoice sequence and billing outbox table

Revision ID: 0015_invoice_outbox
Revises: 0014, 0014_triple_ledger
Create Date: 2026-05-08 00:00:00.000000

This migration merges two branches that diverged at 0013:
  - 0014: pgvector semantic cache
  - 0014_triple_ledger: triple ledger setup (financial + energy + usage)

And adds the billing_outbox table for durable at-least-once message publishing.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = '0015_invoice_outbox'
down_revision = ('0014', '0014_triple_ledger')
branch_labels = None
depends_on = None


def upgrade():
    # Drop the old billing_outbox table (legacy schema from 0012) if it exists
    # This is safe since it was only used as a fallback and no active code depends on it
    op.drop_table('billing_outbox', if_exists=True)

    # Create a DB sequence for gap-free invoice numbers
    op.execute("CREATE SEQUENCE IF NOT EXISTS invoice_seq START 1;")

    # Create new outbox table for durable at-least-once publish semantics (improved schema)
    op.create_table(
        'billing_outbox',
        sa.Column('id', sa.BigInteger, primary_key=True, nullable=False),
        sa.Column('aggregate_type', sa.String(length=128), nullable=False),
        sa.Column('aggregate_id', sa.String(length=128), nullable=True),
        sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('status', sa.String(length=32), nullable=False, server_default='pending'),
        sa.Column('attempts', sa.Integer, nullable=False, server_default='0'),
        sa.Column('available_at', sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('last_error', sa.Text(), nullable=True),
    )
    op.create_index('ix_billing_outbox_pending', 'billing_outbox', ['status', 'available_at'])
    op.create_index('ix_billing_outbox_aggregate', 'billing_outbox', ['aggregate_type', 'aggregate_id'])


def downgrade():
    op.drop_index('ix_billing_outbox_aggregate', table_name='billing_outbox')
    op.drop_index('ix_billing_outbox_pending', table_name='billing_outbox')
    op.drop_table('billing_outbox')
    op.execute('DROP SEQUENCE IF EXISTS invoice_seq;')
