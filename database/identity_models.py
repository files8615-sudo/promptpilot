"""
Identity Federation & RBAC Models — Phase 2, 5
===============================================

New tables added in this module:
  - user_identities    : provider-scoped identity records (Phase 2)
  - oauth_accounts     : provider token metadata, never plaintext (Phase 2)
  - user_sessions      : Supabase session tracking with device fingerprints (Phase 2)
  - org_roles          : RBAC role definitions per organization (Phase 5)
  - org_memberships    : User-to-org membership with assigned role (Phase 5)
  - workspace_permissions : Fine-grained workspace access grants (Phase 5)
  - sso_configurations : Enterprise SSO config per org (Phase 8)
  - scim_tokens        : SCIM provisioning tokens (Phase 8)
  - domain_verifications: Org domain ownership verification (Phase 8)
  - auth_events        : Auth observability audit log (Phase 7)

Identity uniqueness constraint:
  (provider, provider_user_id) — NOT email alone.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import relationship

from database.models import Base, utcnow


# ── Phase 2: Identity Federation ─────────────────────────────────────────────

class UserIdentity(Base):
    """
    Provider-scoped identity linked to a local user account.

    Uniqueness: (provider, provider_user_id) — NOT email alone.
    This allows a user to have the same email on multiple providers
    without creating phantom account merges.

    Supported providers: google, github, microsoft, saml, okta
    """
    __tablename__ = "user_identities"

    id               = Column(BigInteger, primary_key=True, autoincrement=True)
    user_id          = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)

    # Provider identity
    provider         = Column(String(50), nullable=False)            # google | github | microsoft | saml | okta
    provider_user_id = Column(String(255), nullable=False)           # stable unique ID from provider (NOT email)
    email            = Column(String(255), nullable=True)            # informational only; not used for uniqueness
    display_name     = Column(String(255), nullable=True)
    avatar_url       = Column(String(2048), nullable=True)

    # Lifecycle
    linked_at        = Column(DateTime, nullable=False, default=utcnow)
    last_seen_at     = Column(DateTime, nullable=True)
    is_primary       = Column(Boolean, nullable=False, default=False)  # primary login method
    metadata_        = Column("metadata", JSON, nullable=True)         # provider-specific claims (read-only)

    # Relationships
    user = relationship("User", foreign_keys=[user_id])

    __table_args__ = (
        # Core uniqueness: one identity record per (provider, external ID)
        UniqueConstraint("provider", "provider_user_id", name="uq_identity_provider_uid"),
        Index("ix_user_identities_user_provider", "user_id", "provider"),
        CheckConstraint(
            "provider IN ('google', 'github', 'microsoft', 'saml', 'okta', 'email', 'phone')",
            name="ck_user_identity_provider",
        ),
    )

    def __repr__(self) -> str:
        return f"<UserIdentity user={self.user_id} provider={self.provider} uid={self.provider_user_id}>"


class OAuthAccount(Base):
    """
    OAuth provider account metadata.

    SECURITY: Access tokens and refresh tokens are NEVER stored here.
    Supabase holds all OAuth tokens server-side. This table stores
    only non-sensitive metadata for UX (connected accounts list, etc.)
    """
    __tablename__ = "oauth_accounts"

    id               = Column(BigInteger, primary_key=True, autoincrement=True)
    user_id          = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    identity_id      = Column(BigInteger, ForeignKey("user_identities.id", ondelete="CASCADE"), nullable=True)

    provider         = Column(String(50), nullable=False)
    provider_account_id = Column(String(255), nullable=False)

    # Non-sensitive metadata (scopes granted, etc.)
    granted_scopes   = Column(JSON, nullable=True)                   # e.g. ["openid", "email", "profile"]
    provider_metadata = Column(JSON, nullable=True)                  # avatar, name from provider at link time

    # Lifecycle — NO TOKEN STORAGE
    connected_at     = Column(DateTime, nullable=False, default=utcnow)
    last_used_at     = Column(DateTime, nullable=True)
    disconnected_at  = Column(DateTime, nullable=True)               # soft-delete on revoke

    __table_args__ = (
        UniqueConstraint("provider", "provider_account_id", name="uq_oauth_provider_account"),
        Index("ix_oauth_accounts_user_provider", "user_id", "provider"),
    )


class UserSession(Base):
    """
    Supabase session tracker. Session lifecycle (tokens) lives in Supabase.
    This table tracks device fingerprints and anomaly signals.

    SECURITY: refresh_token_hash stores SHA-256 of the token's jti only,
    never the raw token.
    """
    __tablename__ = "user_sessions"

    id                 = Column(BigInteger, primary_key=True, autoincrement=True)
    user_id            = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    supabase_session_id = Column(String(255), nullable=True, index=True)   # Supabase session UUID

    # Auth method that created this session
    auth_method        = Column(String(50), nullable=False)           # jwt | api_key | oauth | saml | mfa
    provider           = Column(String(50), nullable=True)            # google | github | email | etc.

    # Device fingerprint (for impossible travel detection)
    ip_address         = Column(String(45), nullable=True)
    user_agent         = Column(String(512), nullable=True)
    country_code       = Column(String(2), nullable=True)
    city               = Column(String(100), nullable=True)

    # Lifecycle
    created_at         = Column(DateTime, nullable=False, default=utcnow, index=True)
    last_active_at     = Column(DateTime, nullable=True)
    expires_at         = Column(DateTime, nullable=True)
    terminated_at      = Column(DateTime, nullable=True)              # explicit revoke
    termination_reason = Column(String(100), nullable=True)           # user_logout | admin_revoke | suspicious

    # MFA status
    mfa_verified       = Column(Boolean, nullable=False, default=False)
    mfa_method         = Column(String(50), nullable=True)            # totp | sms | webauthn

    __table_args__ = (
        Index("ix_user_sessions_user_active", "user_id", "terminated_at"),
        Index("ix_user_sessions_created", "created_at"),
    )


# ── Phase 5: Organization & RBAC ─────────────────────────────────────────────

class OrgRole(Base):
    """
    RBAC role definitions. Built-in roles are seeded at startup.
    Orgs can also define custom roles (future).

    Built-in roles (in ascending privilege order):
      readonly < analyst < developer < admin < owner
    """
    __tablename__ = "org_roles"

    id          = Column(Integer, primary_key=True, autoincrement=True)
    name        = Column(String(50), nullable=False)                  # owner | admin | developer | analyst | readonly
    display_name = Column(String(100), nullable=False)
    org_id      = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True, index=True)
    # org_id=NULL → system built-in role (available to all orgs)
    is_builtin  = Column(Boolean, nullable=False, default=True)
    permissions = Column(JSON, nullable=False, default=list)          # ["inference:read", "workspace:*", ...]
    created_at  = Column(DateTime, nullable=False, default=utcnow)

    __table_args__ = (
        UniqueConstraint("name", "org_id", name="uq_org_role_name"),
        Index("ix_org_roles_org", "org_id"),
    )


class OrgMembership(Base):
    """
    User membership in an organization with an assigned role.
    Replaces the simpler OrganizationMember for full RBAC support.

    Enforcement:
      - owner: can do everything including deleting org and transferring ownership
      - admin: can manage members, api keys, billing settings
      - developer: can create workspaces and API keys
      - analyst: read-only to dashboards and usage data
      - readonly: can only view shared resources
    """
    __tablename__ = "org_memberships"

    id              = Column(BigInteger, primary_key=True, autoincrement=True)
    org_id          = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id         = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role_name       = Column(String(50), nullable=False, default="developer")  # denormalized for fast lookup

    # Provisioning source
    invited_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    invitation_email = Column(String(255), nullable=True)
    invitation_accepted_at = Column(DateTime, nullable=True)
    provisioning_source = Column(String(50), nullable=False, default="manual")  # manual | scim | sso

    # Lifecycle
    created_at      = Column(DateTime, nullable=False, default=utcnow)
    updated_at      = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)
    suspended_at    = Column(DateTime, nullable=True)
    suspension_reason = Column(String(255), nullable=True)

    __table_args__ = (
        UniqueConstraint("org_id", "user_id", name="uq_org_membership"),
        Index("ix_org_memberships_user", "user_id"),
        CheckConstraint(
            "role_name IN ('owner', 'admin', 'developer', 'analyst', 'readonly')",
            name="ck_org_membership_role",
        ),
    )


class WorkspacePermission(Base):
    """
    Fine-grained workspace access grants.
    Workspace memory is scoped to org (Phase 5 requirement).
    Grants here override org-level role defaults for a specific workspace.
    """
    __tablename__ = "workspace_permissions"

    id           = Column(BigInteger, primary_key=True, autoincrement=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id      = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    org_id       = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True, index=True)
    # user_id XOR org_id — grant to a specific user or entire org
    permission   = Column(String(50), nullable=False)                # read | write | admin | none
    granted_by   = Column(Integer, ForeignKey("users.id"), nullable=True)
    granted_at   = Column(DateTime, nullable=False, default=utcnow)
    expires_at   = Column(DateTime, nullable=True)

    __table_args__ = (
        Index("ix_workspace_perms_workspace", "workspace_id"),
        CheckConstraint(
            "permission IN ('read', 'write', 'admin', 'none')",
            name="ck_workspace_permission",
        ),
    )


# ── Phase 8: Enterprise SSO / SAML / SCIM ────────────────────────────────────

class SSOConfiguration(Base):
    """
    Enterprise SSO configuration per organization.
    Supports SAML 2.0, OIDC (Microsoft Entra, Okta), and future providers.
    Plugs into the IdentityProviderAdapter framework.
    """
    __tablename__ = "sso_configurations"

    id             = Column(Integer, primary_key=True, autoincrement=True)
    org_id         = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)

    # Provider type
    provider_type  = Column(String(50), nullable=False)               # saml | oidc | entra | okta
    display_name   = Column(String(100), nullable=True)

    # SAML fields (encrypted at rest via application-level encryption)
    saml_entity_id         = Column(Text, nullable=True)
    saml_sso_url           = Column(Text, nullable=True)
    saml_certificate_hash  = Column(String(64), nullable=True)        # SHA-256 of IdP cert (never raw cert)
    saml_attribute_map     = Column(JSON, nullable=True)              # {email: "...", name: "..."}

    # OIDC fields
    oidc_client_id         = Column(String(255), nullable=True)
    oidc_discovery_url     = Column(Text, nullable=True)
    oidc_scopes            = Column(JSON, nullable=True)

    # Configuration state
    is_active      = Column(Boolean, nullable=False, default=False)   # requires admin activation
    enforced       = Column(Boolean, nullable=False, default=False)   # force SSO (disable password login)
    just_in_time_provisioning = Column(Boolean, nullable=False, default=True)  # auto-create users on SSO login

    # Audit
    configured_by  = Column(Integer, ForeignKey("users.id"), nullable=True)
    verified_at    = Column(DateTime, nullable=True)
    created_at     = Column(DateTime, nullable=False, default=utcnow)
    updated_at     = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        CheckConstraint(
            "provider_type IN ('saml', 'oidc', 'entra', 'okta', 'google_workspace')",
            name="ck_sso_provider_type",
        ),
    )


class ScimToken(Base):
    """
    SCIM 2.0 provisioning bearer tokens for automated user/group sync.
    Format: scim-{org_prefix}.{secret} — stored hashed only.
    """
    __tablename__ = "scim_tokens"

    id             = Column(Integer, primary_key=True, autoincrement=True)
    org_id         = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    token_prefix   = Column(String(12), nullable=False)
    token_hash     = Column(String(64), nullable=False, unique=True)   # SHA-256
    description    = Column(String(255), nullable=True)

    created_by     = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at     = Column(DateTime, nullable=False, default=utcnow)
    last_used_at   = Column(DateTime, nullable=True)
    revoked_at     = Column(DateTime, nullable=True)

    __table_args__ = (
        Index("ix_scim_tokens_org_active", "org_id", "revoked_at"),
    )


class DomainVerification(Base):
    """
    Workspace/org domain ownership verification.
    Required before enabling SSO to prevent org hijacking via email domain.
    """
    __tablename__ = "domain_verifications"

    id              = Column(Integer, primary_key=True, autoincrement=True)
    org_id          = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    domain          = Column(String(253), nullable=False)             # RFC 1035 max length

    # Verification method
    method          = Column(String(30), nullable=False, default="dns_txt")  # dns_txt | html_meta | file
    challenge_token = Column(String(64), nullable=False)              # Random challenge (not secret)
    verified        = Column(Boolean, nullable=False, default=False)
    verified_at     = Column(DateTime, nullable=True)

    created_at      = Column(DateTime, nullable=False, default=utcnow)
    expires_at      = Column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("org_id", "domain", name="uq_domain_verification_org"),
        Index("ix_domain_verifications_domain", "domain"),
    )


# ── Phase 7: Auth Events / Observability ─────────────────────────────────────

class AuthEvent(Base):
    """
    Append-only auth observability log.
    Every significant auth event is written here for anomaly detection,
    compliance reporting, and security dashboards.

    NEVER deleted; archive to cold storage after retention window.
    """
    __tablename__ = "auth_events"

    id              = Column(BigInteger, primary_key=True, autoincrement=True)

    # Who
    user_id         = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    org_id          = Column(Integer, ForeignKey("organizations.id"), nullable=True, index=True)
    api_key_prefix  = Column(String(12), nullable=True)

    # What
    event_type      = Column(String(60), nullable=False, index=True)
    # Event types: login_success | login_failure | logout | oauth_link | oauth_unlink |
    #              token_refresh | api_key_created | api_key_revoked | api_key_used |
    #              rbac_denied | mfa_success | mfa_failure | sso_login | scim_sync |
    #              bypass_attempt | replay_detected | impossible_travel | rate_limit_hit |
    #              session_revoked | privilege_escalation_attempt

    auth_method     = Column(String(50), nullable=True)               # jwt | api_key | oauth | saml | mfa
    provider        = Column(String(50), nullable=True)               # google | github | email | saml

    # Context
    ip_address      = Column(String(45), nullable=True, index=True)
    user_agent      = Column(String(512), nullable=True)
    country_code    = Column(String(2), nullable=True)
    request_id      = Column(String(36), nullable=True)
    session_id      = Column(String(255), nullable=True)
    endpoint        = Column(String(255), nullable=True)

    # Outcome
    success         = Column(Boolean, nullable=False, default=True)
    failure_reason  = Column(String(255), nullable=True)
    risk_score      = Column(Integer, nullable=True)                  # 0-100

    # Anomaly flags
    is_suspicious   = Column(Boolean, nullable=False, default=False)
    anomaly_type    = Column(String(100), nullable=True)              # impossible_travel | velocity_abuse | etc.

    metadata_       = Column("metadata", JSON, nullable=True)         # additional structured context

    ts              = Column(DateTime, nullable=False, default=utcnow, index=True)

    __table_args__ = (
        Index("ix_auth_events_user_ts", "user_id", "ts"),
        Index("ix_auth_events_org_ts", "org_id", "ts"),
        Index("ix_auth_events_type_ts", "event_type", "ts"),
        Index("ix_auth_events_suspicious", "is_suspicious", "ts"),
    )


# ── Enhanced Organization (patch via alembic) ─────────────────────────────────
# The Organization table in models.py is augmented in identity_migration.
# These columns are documented here for the migration script reference:
#
#   slug              VARCHAR(60) UNIQUE      — URL-safe identifier
#   plan_tier         VARCHAR(30)             — free | growth | enterprise
#   sso_enabled       BOOLEAN DEFAULT FALSE   — SSO enforcement flag
#   allowed_auth_methods JSON DEFAULT ["jwt","api_key"]
#   max_members       INTEGER DEFAULT 5       — plan-enforced limit
#   max_api_keys      INTEGER DEFAULT 10
#   ip_allowlist      JSON DEFAULT []         — CIDR blocks
#   suspended_at      TIMESTAMP
#   suspension_reason TEXT
#   metadata_         JSON
