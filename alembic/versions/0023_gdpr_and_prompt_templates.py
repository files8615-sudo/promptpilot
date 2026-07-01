"""
Add GDPR deletion audit log table and prompt templates with versioning.

Revision ID: 0023_gdpr_and_prompt_templates
Revises: 0022_p13_p14_p15_schemas
Create Date: 2026-07-01
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers
revision = '0023_gdpr_and_prompt_templates'
down_revision = '0022_p13_p14_p15_schemas'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── GDPR deletion audit log ─────────────────────────────────────────────
    # Intentionally NOT FK-linked to users table so it survives user deletion.
    op.create_table(
        'deletion_audit_log',
        sa.Column('id',           sa.Integer,     primary_key=True,  autoincrement=True),
        sa.Column('user_id',      sa.Integer,     nullable=False,    index=True),
        sa.Column('requested_by', sa.String(255), nullable=False),
        sa.Column('deleted_at',   sa.DateTime(timezone=True), nullable=False),
        sa.Column('gdpr_article', sa.String(50),  nullable=False, default='Article 17'),
    )
    op.create_index('ix_deletion_audit_user_id', 'deletion_audit_log', ['user_id'])

    # ── Prompt templates ─────────────────────────────────────────────────────
    # Guard: only create if not already exists (0007 may have created it)
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = inspector.get_table_names()

    if 'prompt_templates' not in existing_tables:
        op.create_table(
            'prompt_templates',
            sa.Column('id',              sa.Integer,     primary_key=True),
            sa.Column('user_id',         sa.Integer,     sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
            sa.Column('name',            sa.String(255), nullable=False),
            sa.Column('description',     sa.Text,        server_default=''),
            sa.Column('current_version', sa.Integer,     server_default='1', nullable=False),
            sa.Column('is_public',       sa.Boolean,     server_default='false'),
            sa.Column('created_at',      sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at',      sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_prompt_templates_user_id', 'prompt_templates', ['user_id'])

    if 'prompt_versions' not in existing_tables:
        op.create_table(
            'prompt_versions',
            sa.Column('id',             sa.Integer,     primary_key=True),
            sa.Column('template_id',    sa.Integer,     sa.ForeignKey('prompt_templates.id', ondelete='CASCADE'), nullable=False),
            sa.Column('version_number', sa.Integer,     nullable=False),
            sa.Column('content',        sa.Text,        nullable=False),
            sa.Column('content_hash',   sa.String(64),  nullable=False),
            sa.Column('commit_message', sa.String(500), server_default=''),
            sa.Column('created_at',     sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('created_by',     sa.Integer,     sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        )
        op.create_index('ix_prompt_versions_template_id', 'prompt_versions', ['template_id'])
        op.create_unique_constraint(
            'uq_prompt_versions_template_version',
            'prompt_versions', ['template_id', 'version_number']
        )


def downgrade() -> None:
    op.drop_table('deletion_audit_log')
    # Note: prompt_templates and prompt_versions may be dropped by 0007 downgrade
    # Only drop them here if created in this migration
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = inspector.get_table_names()
    if 'prompt_versions' in existing_tables:
        op.drop_table('prompt_versions')
    if 'prompt_templates' in existing_tables:
        op.drop_table('prompt_templates')
