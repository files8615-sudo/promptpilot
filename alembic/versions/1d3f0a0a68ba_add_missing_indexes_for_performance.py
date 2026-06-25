"""add_missing_indexes_for_performance

Revision ID: 1d3f0a0a68ba
Revises: 9072ebd5962b
Create Date: 2026-06-24 13:02:52.826129
"""
from alembic import op
import sqlalchemy as sa

revision = '1d3f0a0a68ba'
down_revision = '9072ebd5962b'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        'ix_subscriptions_external_customer_id',
        'subscriptions',
        ['external_customer_id'],
        unique=False
    )
    
    op.create_index(
        'ix_financial_ledger_created_at',
        'financial_ledger',
        ['created_at'],
        unique=False
    )
    
    op.create_index(
        'ix_audit_log_user_created',
        'audit_log',
        ['user_id', 'created_at'],
        unique=False
    )
    
    op.create_index(
        'ix_processed_webhook_status',
        'processed_webhooks',
        ['status', 'created_at'],
        unique=False
    )


def downgrade() -> None:
    op.drop_index('ix_processed_webhook_status', table_name='processed_webhooks')
    op.drop_index('ix_audit_log_user_created', table_name='audit_log')
    op.drop_index('ix_financial_ledger_created_at', table_name='financial_ledger')
    op.drop_index('ix_subscriptions_external_customer_id', table_name='subscriptions')
