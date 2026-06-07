"""
Alembic Migration: Identity Federation, RBAC, SSO, Observability
================================================================
Revision:  20260527_identity_rbac_federation
Creates:
  - user_identities
  - oauth_accounts
  - user_sessions
  - org_roles
  - org_memberships
  - workspace_permissions
  - sso_configurations
  - scim_tokens
  - domain_verifications
  - auth_events

Alters:
  - organizations: adds slug, plan_tier, sso_enabled, allowed_auth_methods,
                   max_members, max_api_keys, ip_allowlist, suspended_at
  - api_keys: adds org_id FK (org-scoped keys, Phase 5)

Rollback strategy: full downgrade() removes all new tables and altered columns.
"""

from alembic import op
import sqlalchemy as sa


revision = "20260527_identity_rbac"
down_revision = None          # Set to your current head revision
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── user_identities ───────────────────────────────────────────────────────
    op.create_table(
        "user_identities",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider", sa.String(50), nullable=False),
        sa.Column("provider_user_id", sa.String(255), nullable=False),
        sa.Column("email", sa.String(255), nullable=True),
        sa.Column("display_name", sa.String(255), nullable=True),
        sa.Column("avatar_url", sa.String(2048), nullable=True),
        sa.Column("linked_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("last_seen_at", sa.DateTime(), nullable=True),
        sa.Column("is_primary", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("metadata", sa.JSON(), nullable=True),
        sa.UniqueConstraint("provider", "provider_user_id", name="uq_identity_provider_uid"),
    )
    op.create_index("ix_user_identities_user_id", "user_identities", ["user_id"])
    op.create_index("ix_user_identities_user_provider", "user_identities", ["user_id", "provider"])

    # ── oauth_accounts ────────────────────────────────────────────────────────
    op.create_table(
        "oauth_accounts",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("identity_id", sa.BigInteger(), sa.ForeignKey("user_identities.id", ondelete="CASCADE"), nullable=True),
        sa.Column("provider", sa.String(50), nullable=False),
        sa.Column("provider_account_id", sa.String(255), nullable=False),
        sa.Column("granted_scopes", sa.JSON(), nullable=True),
        sa.Column("provider_metadata", sa.JSON(), nullable=True),
        sa.Column("connected_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
        sa.Column("disconnected_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("provider", "provider_account_id", name="uq_oauth_provider_account"),
    )
    op.create_index("ix_oauth_accounts_user_provider", "oauth_accounts", ["user_id", "provider"])

    # ── user_sessions ─────────────────────────────────────────────────────────
    op.create_table(
        "user_sessions",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("supabase_session_id", sa.String(255), nullable=True),
        sa.Column("auth_method", sa.String(50), nullable=False),
        sa.Column("provider", sa.String(50), nullable=True),
        sa.Column("ip_address", sa.String(45), nullable=True),
        sa.Column("user_agent", sa.String(512), nullable=True),
        sa.Column("country_code", sa.String(2), nullable=True),
        sa.Column("city", sa.String(100), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("last_active_at", sa.DateTime(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.Column("terminated_at", sa.DateTime(), nullable=True),
        sa.Column("termination_reason", sa.String(100), nullable=True),
        sa.Column("mfa_verified", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("mfa_method", sa.String(50), nullable=True),
    )
    op.create_index("ix_user_sessions_user_id", "user_sessions", ["user_id"])
    op.create_index("ix_user_sessions_supabase_id", "user_sessions", ["supabase_session_id"])
    op.create_index("ix_user_sessions_user_active", "user_sessions", ["user_id", "terminated_at"])

    # ── org_roles ─────────────────────────────────────────────────────────────
    op.create_table(
        "org_roles",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(50), nullable=False),
        sa.Column("display_name", sa.String(100), nullable=False),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True),
        sa.Column("is_builtin", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("permissions", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("name", "org_id", name="uq_org_role_name"),
    )
    op.create_index("ix_org_roles_org_id", "org_roles", ["org_id"])

    # Seed built-in roles (org_id=NULL means global)
    op.execute("""
        INSERT INTO org_roles (name, display_name, org_id, is_builtin, permissions) VALUES
        ('owner',     'Owner',     NULL, TRUE, '["*"]'),
        ('admin',     'Admin',     NULL, TRUE, '["inference:read","optimization:write","billing:read","workspace:*","insights:read","admin:members","admin:api_keys"]'),
        ('developer', 'Developer', NULL, TRUE, '["inference:read","optimization:write","workspace:*"]'),
        ('analyst',   'Analyst',   NULL, TRUE, '["inference:read","billing:read","insights:read"]'),
        ('readonly',  'Read Only', NULL, TRUE, '["inference:read"]')
    """)

    # ── org_memberships ───────────────────────────────────────────────────────
    op.create_table(
        "org_memberships",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role_name", sa.String(50), nullable=False, server_default="developer"),
        sa.Column("invited_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("invitation_email", sa.String(255), nullable=True),
        sa.Column("invitation_accepted_at", sa.DateTime(), nullable=True),
        sa.Column("provisioning_source", sa.String(50), nullable=False, server_default="manual"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("suspended_at", sa.DateTime(), nullable=True),
        sa.Column("suspension_reason", sa.String(255), nullable=True),
        sa.UniqueConstraint("org_id", "user_id", name="uq_org_membership"),
    )
    op.create_index("ix_org_memberships_user_id", "org_memberships", ["user_id"])
    op.create_index("ix_org_memberships_org_id", "org_memberships", ["org_id"])

    # ── workspace_permissions ─────────────────────────────────────────────────
    op.create_table(
        "workspace_permissions",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("workspace_id", sa.Integer(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True),
        sa.Column("permission", sa.String(50), nullable=False),
        sa.Column("granted_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("granted_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_workspace_permissions_workspace", "workspace_permissions", ["workspace_id"])

    # ── sso_configurations ────────────────────────────────────────────────────
    op.create_table(
        "sso_configurations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("provider_type", sa.String(50), nullable=False),
        sa.Column("display_name", sa.String(100), nullable=True),
        sa.Column("saml_entity_id", sa.Text(), nullable=True),
        sa.Column("saml_sso_url", sa.Text(), nullable=True),
        sa.Column("saml_certificate_hash", sa.String(64), nullable=True),
        sa.Column("saml_attribute_map", sa.JSON(), nullable=True),
        sa.Column("oidc_client_id", sa.String(255), nullable=True),
        sa.Column("oidc_discovery_url", sa.Text(), nullable=True),
        sa.Column("oidc_scopes", sa.JSON(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("enforced", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("just_in_time_provisioning", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("configured_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("verified_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_sso_configurations_org_id", "sso_configurations", ["org_id"])

    # ── scim_tokens ───────────────────────────────────────────────────────────
    op.create_table(
        "scim_tokens",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_prefix", sa.String(12), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("description", sa.String(255), nullable=True),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_scim_tokens_org_active", "scim_tokens", ["org_id", "revoked_at"])

    # ── domain_verifications ──────────────────────────────────────────────────
    op.create_table(
        "domain_verifications",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("domain", sa.String(253), nullable=False),
        sa.Column("method", sa.String(30), nullable=False, server_default="dns_txt"),
        sa.Column("challenge_token", sa.String(64), nullable=False),
        sa.Column("verified", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("verified_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("org_id", "domain", name="uq_domain_verification_org"),
    )
    op.create_index("ix_domain_verifications_domain", "domain_verifications", ["domain"])

    # ── auth_events ───────────────────────────────────────────────────────────
    op.create_table(
        "auth_events",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("organizations.id"), nullable=True),
        sa.Column("api_key_prefix", sa.String(12), nullable=True),
        sa.Column("event_type", sa.String(60), nullable=False),
        sa.Column("auth_method", sa.String(50), nullable=True),
        sa.Column("provider", sa.String(50), nullable=True),
        sa.Column("ip_address", sa.String(45), nullable=True),
        sa.Column("user_agent", sa.String(512), nullable=True),
        sa.Column("country_code", sa.String(2), nullable=True),
        sa.Column("request_id", sa.String(36), nullable=True),
        sa.Column("session_id", sa.String(255), nullable=True),
        sa.Column("endpoint", sa.String(255), nullable=True),
        sa.Column("success", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("failure_reason", sa.String(255), nullable=True),
        sa.Column("risk_score", sa.Integer(), nullable=True),
        sa.Column("is_suspicious", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("anomaly_type", sa.String(100), nullable=True),
        sa.Column("metadata", sa.JSON(), nullable=True),
        sa.Column("ts", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_auth_events_user_ts", "auth_events", ["user_id", "ts"])
    op.create_index("ix_auth_events_org_ts", "auth_events", ["org_id", "ts"])
    op.create_index("ix_auth_events_type_ts", "auth_events", ["event_type", "ts"])
    op.create_index("ix_auth_events_suspicious", "auth_events", ["is_suspicious", "ts"])
    op.create_index("ix_auth_events_ip_ts", "auth_events", ["ip_address", "ts"])

    # ── Alter: organizations — add enterprise fields ───────────────────────────
    op.add_column("organizations", sa.Column("slug", sa.String(60), nullable=True, unique=True))
    op.add_column("organizations", sa.Column("plan_tier", sa.String(30), nullable=True, server_default="free"))
    op.add_column("organizations", sa.Column("sso_enabled", sa.Boolean(), nullable=False, server_default="false"))
    op.add_column("organizations", sa.Column("allowed_auth_methods", sa.JSON(), nullable=True))
    op.add_column("organizations", sa.Column("max_members", sa.Integer(), nullable=False, server_default="5"))
    op.add_column("organizations", sa.Column("max_api_keys", sa.Integer(), nullable=False, server_default="10"))
    op.add_column("organizations", sa.Column("ip_allowlist", sa.JSON(), nullable=True))
    op.add_column("organizations", sa.Column("suspended_at", sa.DateTime(), nullable=True))
    op.add_column("organizations", sa.Column("suspension_reason", sa.Text(), nullable=True))
    op.add_column("organizations", sa.Column("metadata_", sa.JSON(), nullable=True))
    op.create_index("ix_organizations_slug", "organizations", ["slug"], unique=True)

    # ── Alter: api_keys — add org_id for org-scoped keys (Phase 5) ───────────
    op.add_column("api_keys", sa.Column(
        "org_id", sa.Integer(),
        sa.ForeignKey("organizations.id", ondelete="SET NULL"),
        nullable=True, index=True,
    ))
    op.create_index("ix_api_keys_org_active", "api_keys", ["org_id", "revoked_at"])


def downgrade() -> None:
    # Revert api_keys
    op.drop_index("ix_api_keys_org_active", "api_keys")
    op.drop_column("api_keys", "org_id")

    # Revert organizations
    for col in ("slug", "plan_tier", "sso_enabled", "allowed_auth_methods",
                "max_members", "max_api_keys", "ip_allowlist", "suspended_at",
                "suspension_reason", "metadata_"):
        op.drop_column("organizations", col)
    op.drop_index("ix_organizations_slug", "organizations")

    # Drop all new tables (reverse dependency order)
    for table in (
        "auth_events", "domain_verifications", "scim_tokens",
        "sso_configurations", "workspace_permissions", "org_memberships",
        "org_roles", "user_sessions", "oauth_accounts", "user_identities",
    ):
        op.drop_table(table)
