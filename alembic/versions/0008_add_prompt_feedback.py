"""0008_add_prompt_feedback

Create prompt_feedback table for HITL thumbs up/down feedback.

Revision ID: 0008
Revises: 0007
"""
from alembic import op
import sqlalchemy as sa

revision = '0008'
down_revision = '0007_add_prompt_versions'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'prompt_feedback',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('version_id', sa.String(64), nullable=False, index=True),
        sa.Column('trace_id', sa.String(64), nullable=True, index=True),
        sa.Column('user_id', sa.String(255), nullable=True, index=True),
        sa.Column('rating', sa.String(10), nullable=False),
        sa.Column('comment', sa.Text(), nullable=True),
        sa.Column('metadata_json', sa.JSON(), nullable=True),
        sa.Column('org_id', sa.Integer(), nullable=True, index=True),
        sa.Column('tenant_id', sa.String(36), nullable=True, index=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now()),
    )


def downgrade():
    op.drop_table('prompt_feedback')
