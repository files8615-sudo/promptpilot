"""Add invoices table for invoice tracking and generation.

Revision ID: 0018_invoices
Revises: 0017_webhook_delivery_log
Create Date: 2026-05-08 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = '0018_invoices'
down_revision = '0017_webhook_delivery_log'
branch_labels = None
depends_on = None


def upgrade():
    # Invoices table for invoice tracking
    op.create_table(
        'invoices',
        sa.Column('id', sa.BigInteger, primary_key=True, nullable=False),
        sa.Column('org_id', sa.String(length=128), nullable=False),
        sa.Column('invoice_number', sa.String(length=32), nullable=False),
        sa.Column('currency', sa.String(length=3), nullable=False),  # ISO 4217 (USD, INR)
        sa.Column('gross_amount', sa.Numeric(18, 2), nullable=False),
        sa.Column('tax_rate', sa.Numeric(5, 4), nullable=False),  # e.g. 0.1800 for 18%
        sa.Column('tax_amount', sa.Numeric(18, 2), nullable=False),
        sa.Column('tax_type', sa.String(length=32), nullable=False),  # GST, IGST, VAT, EXEMPT
        sa.Column('hsn_sac_code', sa.String(length=12), nullable=False),  # e.g. 998314
        sa.Column('net_amount', sa.Numeric(18, 2), nullable=False),
        sa.Column('status', sa.String(length=32), nullable=False, server_default='draft'),  # draft, finalized, paid, expired
        sa.Column('pdf_url', sa.String(length=512), nullable=True),  # signed S3 URL
        sa.Column('generated_at', sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column('paid_at', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('due_at', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('updated_at', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text('now()')),
    )
    
    # Unique constraint on invoice_number (prevents duplicates)
    op.create_unique_constraint(
        'uq_invoices_invoice_number',
        'invoices',
        ['invoice_number'],
    )
    
    # Indexes for queries
    op.create_index('ix_invoices_org_id', 'invoices', ['org_id'])
    op.create_index('ix_invoices_status', 'invoices', ['status', 'generated_at'])
    op.create_index('ix_invoices_paid_at', 'invoices', ['paid_at'])


def downgrade():
    op.drop_index('ix_invoices_paid_at', table_name='invoices')
    op.drop_index('ix_invoices_status', table_name='invoices')
    op.drop_index('ix_invoices_org_id', table_name='invoices')
    op.drop_constraint('uq_invoices_invoice_number', 'invoices', type_='unique')
    op.drop_table('invoices')
