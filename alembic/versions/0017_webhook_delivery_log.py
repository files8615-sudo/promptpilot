"""Add webhook_delivery_log table for audit trail and replay protection.

Revision ID: 0017_webhook_delivery_log
Revises: 0016_reconciliation_audit
Create Date: 2026-05-08 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = '0017_webhook_delivery_log'
down_revision = '0016_reconciliation_audit'
branch_labels = None
depends_on = None


def upgrade():
    # Table to track all webhook deliveries (for idempotency + audit)
    op.create_table(
        'webhook_delivery_log',
        sa.Column('id', sa.BigInteger, primary_key=True, nullable=False),
        sa.Column('provider', sa.String(length=32), nullable=False),  # razorpay, stripe
        sa.Column('webhook_id', sa.String(length=128), nullable=False),  # payment_id, event_id
        sa.Column('event_type', sa.String(length=128), nullable=False),  # payment.captured, charge.succeeded
        sa.Column('payload_hash', sa.String(length=64), nullable=True),  # SHA256 for dedup
        sa.Column('signature_valid', sa.Boolean, nullable=False, server_default='false'),
        sa.Column('status_code', sa.Integer, nullable=False),  # 200, 400, 401, etc.
        sa.Column('delivery_count', sa.Integer, nullable=False, server_default='1'),
        sa.Column('delivered_at', sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column('last_delivered_at', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text('now()')),
    )
    
    # Composite unique constraint for replay protection
    op.create_unique_constraint(
        'uq_webhook_delivery_provider_id',
        'webhook_delivery_log',
        ['provider', 'webhook_id'],
    )
    
    # Indexes for quick lookups
    op.create_index('ix_webhook_delivery_delivered_at', 'webhook_delivery_log', ['delivered_at'])
    op.create_index('ix_webhook_delivery_provider', 'webhook_delivery_log', ['provider', 'delivered_at'])


def downgrade():
    op.drop_index('ix_webhook_delivery_provider', table_name='webhook_delivery_log')
    op.drop_index('ix_webhook_delivery_delivered_at', table_name='webhook_delivery_log')
    op.drop_constraint('uq_webhook_delivery_provider_id', 'webhook_delivery_log', type_='unique')
    op.drop_table('webhook_delivery_log')
