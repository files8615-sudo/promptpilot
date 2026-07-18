"""Add privacy hardening schema

Revision ID: privacy_hardening_001
Revises: 0023_gdpr_and_prompt_templates
Create Date: 2026-07-12

Adds:
- Encrypted prompt storage columns
- Consent management fields
- Legal hold tracking
- Deletion audit log
- Workspace privacy settings
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers
revision = 'privacy_hardening_001'
down_revision = '0023_gdpr_and_prompt_templates'
branch_labels = None
depends_on = None


def upgrade():
    # Add encrypted storage columns to prompt_analyses
    op.add_column('prompt_analyses', sa.Column(
        'encrypted_raw_prompt',
        sa.JSON(),
        nullable=True,
        comment='Envelope-encrypted prompt text (version, encrypted_data, encrypted_dek, nonce, tag)'
    ))
    op.add_column('prompt_analyses', sa.Column(
        'encrypted_best_prompt',
        sa.JSON(),
        nullable=True,
        comment='Envelope-encrypted optimized prompt'
    ))
    op.add_column('prompt_analyses', sa.Column(
        'encryption_version',
        sa.String(10),
        nullable=True,
        server_default='v2',
        comment='Encryption scheme version for migration tracking'
    ))

    # Add consent management fields to users
    op.add_column('users', sa.Column(
        'consent_ai_processing',
        sa.Boolean(),
        nullable=False,
        server_default='true',
        comment='AI processing consent (onboarding)'
    ))
    op.add_column('users', sa.Column(
        'external_ai_enabled',
        sa.Boolean(),
        nullable=False,
        server_default='true',
        comment='Allow external AI provider calls'
    ))
    op.add_column('users', sa.Column(
        'privacy_policy_version',
        sa.String(20),
        nullable=True,
        comment='Accepted privacy policy version (YYYY-MM-DD)'
    ))
    op.add_column('users', sa.Column(
        'terms_version',
        sa.String(20),
        nullable=True,
        comment='Accepted terms version (YYYY-MM-DD)'
    ))

    # Add workspace privacy settings
    op.add_column('workspaces', sa.Column(
        'privacy_mode',
        sa.String(32),
        nullable=False,
        server_default='standard',
        comment='standard | zero_retention | byok'
    ))
    op.add_column('workspaces', sa.Column(
        'data_residency',
        sa.String(10),
        nullable=True,
        comment='US | EU | APAC'
    ))

    # Add retention override to organizations
    op.add_column('organizations', sa.Column(
        'retention_override_days',
        sa.Integer(),
        nullable=True,
        comment='Custom retention period (overrides plan default)'
    ))

    # Create legal_holds table
    op.create_table(
        'legal_holds',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('resource_type', sa.String(50), nullable=False, index=True),
        sa.Column('resource_id', sa.Integer(), nullable=False, index=True),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('placed_by', sa.String(255), nullable=False),
        sa.Column('placed_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column('released_at', sa.DateTime(), nullable=True),
        sa.Column('released_by', sa.String(255), nullable=True),
        sa.UniqueConstraint('resource_type', 'resource_id', name='uq_legal_hold_resource'),
        comment='Legal hold tracking (exempts resources from auto-deletion)'
    )

    # Create deletion_audit table
    op.create_table(
        'deletion_audit',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('deletion_id', sa.String(64), nullable=False, unique=True, index=True),
        sa.Column('user_id', sa.String(255), nullable=False, index=True),
        sa.Column('requested_by', sa.String(255), nullable=False),
        sa.Column('local_status', sa.String(32), nullable=False),
        sa.Column('third_party_status', sa.JSON(), nullable=True),
        sa.Column('certificate', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now(), index=True),
        comment='GDPR deletion audit trail with signed certificates'
    )

    # Create ai_provider_audit table
    op.create_table(
        'ai_provider_audit',
        sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column('request_id', sa.String(128), nullable=False, index=True),
        sa.Column('user_id', sa.String(255), nullable=False, index=True),
        sa.Column('org_id', sa.Integer(), nullable=True, index=True),
        sa.Column('provider', sa.String(32), nullable=False),
        sa.Column('model', sa.String(128), nullable=False),
        sa.Column('prompt_hash', sa.String(64), nullable=False, comment='SHA-256 hash of prompt (not plaintext)'),
        sa.Column('consent_version', sa.String(20), nullable=True),
        sa.Column('workspace_privacy_mode', sa.String(32), nullable=True),
        sa.Column('input_tokens', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('output_tokens', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('cost_usd', sa.Numeric(14, 8), nullable=False, server_default='0'),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now(), index=True),
        sa.UniqueConstraint('request_id', name='uq_ai_audit_request'),
        comment='Audit trail for all external AI provider calls'
    )

    # Add indexes for performance
    op.create_index(
        'ix_prompt_analyses_created_retention',
        'prompt_analyses',
        ['created_at', 'org_id'],
        postgresql_where=sa.text('created_at IS NOT NULL')
    )
    op.create_index(
        'ix_ai_provider_audit_user_created',
        'ai_provider_audit',
        ['user_id', 'created_at']
    )


def downgrade():
    # Drop tables
    op.drop_table('ai_provider_audit')
    op.drop_table('deletion_audit')
    op.drop_table('legal_holds')

    # Drop indexes
    op.drop_index('ix_ai_provider_audit_user_created')
    op.drop_index('ix_prompt_analyses_created_retention', 'prompt_analyses')

    # Remove columns
    op.drop_column('organizations', 'retention_override_days')
    op.drop_column('workspaces', 'data_residency')
    op.drop_column('workspaces', 'privacy_mode')
    op.drop_column('users', 'terms_version')
    op.drop_column('users', 'privacy_policy_version')
    op.drop_column('users', 'external_ai_enabled')
    op.drop_column('users', 'consent_ai_processing')
    op.drop_column('prompt_analyses', 'encryption_version')
    op.drop_column('prompt_analyses', 'encrypted_best_prompt')
    op.drop_column('prompt_analyses', 'encrypted_raw_prompt')
