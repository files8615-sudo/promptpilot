"""Add reconciliation_audit table for tracking wallet reconciliation.

Revision ID: 0016_reconciliation_audit
Revises: 0015_invoice_outbox
Create Date: 2026-05-08 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = '0016_reconciliation_audit'
down_revision = '0015_invoice_outbox'
branch_labels = None
depends_on = None


def upgrade():
    # Table to track reconciliation results over time
    op.create_table(
        'reconciliation_audit',
        sa.Column('id', sa.BigInteger, primary_key=True, nullable=False),
        sa.Column('user_id', sa.String(length=128), nullable=False),
        sa.Column('wallet_cached_balance', sa.BigInteger, nullable=False),
        sa.Column('energy_ledger_sum', sa.BigInteger, nullable=False),
        sa.Column('reserved_balance', sa.BigInteger, nullable=False),
        sa.Column('drift', sa.BigInteger, nullable=False),
        sa.Column('is_drifted', sa.Boolean, nullable=False, server_default='false'),
        sa.Column('checked_at', sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text('now()')),
    )
    
    # Indexes for quick lookups and alerting
    op.create_index('ix_reconciliation_audit_user_id', 'reconciliation_audit', ['user_id'])
    op.create_index('ix_reconciliation_audit_is_drifted', 'reconciliation_audit', ['is_drifted', 'checked_at'])
    op.create_index('ix_reconciliation_audit_checked_at', 'reconciliation_audit', ['checked_at'])


def downgrade():
    op.drop_index('ix_reconciliation_audit_checked_at', table_name='reconciliation_audit')
    op.drop_index('ix_reconciliation_audit_is_drifted', table_name='reconciliation_audit')
    op.drop_index('ix_reconciliation_audit_user_id', table_name='reconciliation_audit')
    op.drop_table('reconciliation_audit')
