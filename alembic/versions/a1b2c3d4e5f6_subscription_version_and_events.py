"""Add subscription_version and subscription_events table

Revision ID: a1b2c3d4e5f6
Revises: (set this to your latest revision ID)
Create Date: 2026-06-02

Changes:
  - subscriptions: ADD COLUMN subscription_version INTEGER NOT NULL DEFAULT 0
  - CREATE TABLE subscription_events (append-only, never updated)
"""
from alembic import op
import sqlalchemy as sa

revision = 'a1b2c3d4e5f6'
down_revision = 'd7e2f3a1b8c9'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── P2-2: Optimistic-lock version on subscriptions ────────────────────────
    op.add_column(
        'subscriptions',
        sa.Column(
            'subscription_version',
            sa.Integer(),
            nullable=False,
            server_default='0',
        ),
    )

    # ── P2-3: Append-only subscription state log ──────────────────────────────
    op.create_table(
        'subscription_events',
        sa.Column('id',                   sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column('user_id',              sa.String(255),  nullable=False),
        sa.Column('org_id',               sa.Integer(),    nullable=True),
        sa.Column('event_type',           sa.String(32),   nullable=False),
        sa.Column('from_plan',            sa.String(50),   nullable=True),
        sa.Column('to_plan',              sa.String(50),   nullable=False),
        sa.Column('provider',             sa.String(32),   nullable=True),
        sa.Column('provider_event_id',    sa.String(255),  nullable=True),
        sa.Column('amount_inr',           sa.Numeric(14, 4), nullable=True),
        sa.Column('subscription_version', sa.Integer(),    nullable=False, server_default='0'),
        sa.Column('created_at',           sa.DateTime(),   nullable=False, server_default=sa.text('NOW()')),
    )

    # Indexes for efficient lookups
    op.create_index('ix_sub_events_user_created',   'subscription_events', ['user_id', 'created_at'])
    op.create_index('ix_sub_events_provider_event', 'subscription_events', ['provider', 'provider_event_id'])

    # Idempotency: prevent duplicate records for the same provider webhook
    op.create_unique_constraint(
        'uq_sub_event_provider_event',
        'subscription_events',
        ['provider', 'provider_event_id'],
    )

    # Row-level security hint: subscription_events should be INSERT-only in production.
    # Consider applying a Postgres policy:
    #   CREATE POLICY no_update ON subscription_events FOR UPDATE USING (false);
    #   CREATE POLICY no_delete ON subscription_events FOR DELETE USING (false);


def downgrade() -> None:
    op.drop_table('subscription_events')
    op.drop_column('subscriptions', 'subscription_version')
