"""Add BillingOutbox table for durable cost ledger fallback.

Revision ID: 0012
Revises: 0011
Create Date: 2025-05-01 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '0012'
down_revision = '0011'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create BillingOutbox table for durable ledger persistence."""
    op.create_table(
        'billing_outbox',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('org_id', sa.Integer(), nullable=True),
        sa.Column('request_id', sa.String(120), nullable=False),
        sa.Column('entry_json', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('processed_at', sa.DateTime(), nullable=True),
        sa.Column('retry_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('last_error', sa.String(255), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('org_id', 'request_id', name='uq_billing_outbox_org_request'),
    )
    op.create_index('ix_billing_outbox_request_id', 'billing_outbox', ['request_id'])
    op.create_index('ix_billing_outbox_org_id', 'billing_outbox', ['org_id'])
    op.create_index('ix_billing_outbox_pending', 'billing_outbox', ['org_id', 'processed_at', 'created_at'])


def downgrade() -> None:
    """Drop BillingOutbox table."""
    op.drop_index('ix_billing_outbox_pending', table_name='billing_outbox')
    op.drop_index('ix_billing_outbox_org_id', table_name='billing_outbox')
    op.drop_index('ix_billing_outbox_request_id', table_name='billing_outbox')
    op.drop_table('billing_outbox')
