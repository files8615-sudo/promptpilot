"""
Migration: 0011_oauth2_pkce_mfa_security

Adds:
  - user_mfa_config table (TOTP enrollment + backup code metadata)
  - auth_events table (all auth-related security audit events)
  - oauth2_sessions table (PKCE flow state persistence)
  - Alters users table to add mfa_enrolled + last_mfa_verified columns

Dialect-aware:
  - PostgreSQL: adds immutable trigger on auth_events (same pattern as 0010)
  - SQLite: table creation only (triggers skipped)
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.engine import Connection


def _is_postgres(conn: Connection) -> bool:
    return conn.dialect.name == "postgresql"


revision    = "0011_oauth2_pkce_mfa_security"
down_revision = "0010_secure_edit_audit_log"
branch_labels = None
depends_on    = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = _is_postgres(bind)

    # ── user_mfa_config ────────────────────────────────────────────────────
    op.create_table(
        "user_mfa_config",
        sa.Column("id",               sa.String(36),  nullable=False),
        sa.Column("user_id",          sa.String(255), nullable=False, index=True),
        sa.Column("enrolled",         sa.Boolean(),   nullable=False, server_default="0"),
        sa.Column("enrolled_at",      sa.DateTime(),  nullable=True),
        sa.Column("last_verified_at", sa.DateTime(),  nullable=True),
        sa.Column("backup_codes_remaining", sa.Integer(), nullable=True),
        sa.Column("totp_algorithm",   sa.String(16),  nullable=True, server_default="SHA1"),
        sa.Column("created_at",       sa.DateTime(),  nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at",       sa.DateTime(),  nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", name="uq_user_mfa_config_user_id"),
    )

    # ── auth_events (immutable audit log) ──────────────────────────────────
    op.create_table(
        "auth_events",
        sa.Column("id",           sa.String(36),   nullable=False),
        sa.Column("event_type",   sa.String(64),   nullable=False),   # login, logout, mfa_verify, token_rotate, secret_rotate
        sa.Column("user_id",      sa.String(255),  nullable=True),
        sa.Column("session_id",   sa.String(255),  nullable=True),
        sa.Column("ip_address",   sa.String(64),   nullable=True),
        sa.Column("user_agent",   sa.Text(),       nullable=True),
        sa.Column("success",      sa.Boolean(),    nullable=False, server_default="1"),
        sa.Column("failure_reason", sa.String(255), nullable=True),
        sa.Column("metadata",     sa.JSON(),       nullable=True),
        sa.Column("created_at",   sa.DateTime(),   nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "event_type IN ('login','logout','mfa_enroll','mfa_verify','mfa_fail','token_rotate',"
            "'secret_rotate','pkce_init','pkce_complete','session_revoked','api_key_rotate',"
            "'exposed_secret','token_reuse')",
            name="ck_auth_events_type",
        ),
    )

    # Index for fast user event lookups
    op.create_index("ix_auth_events_user_id",   "auth_events", ["user_id"])
    op.create_index("ix_auth_events_created_at", "auth_events", ["created_at"])
    op.create_index("ix_auth_events_event_type", "auth_events", ["event_type"])

    # PostgreSQL: immutable trigger on auth_events
    if is_pg:
        op.execute("""
            CREATE OR REPLACE FUNCTION fn_auth_events_immutable()
            RETURNS TRIGGER LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'auth_events rows are immutable: UPDATE/DELETE is prohibited';
            END;
            $$;
        """)
        op.execute("""
            CREATE TRIGGER trg_auth_events_immutable
            BEFORE UPDATE OR DELETE ON auth_events
            FOR EACH ROW EXECUTE FUNCTION fn_auth_events_immutable();
        """)

    # ── oauth2_sessions ────────────────────────────────────────────────────
    op.create_table(
        "oauth2_sessions",
        sa.Column("id",            sa.String(36),   nullable=False),
        sa.Column("state",         sa.String(255),  nullable=False, unique=True),
        sa.Column("redirect_uri",  sa.Text(),       nullable=False),
        sa.Column("scopes",        sa.Text(),       nullable=True),
        sa.Column("code_challenge",sa.String(255),  nullable=False),
        sa.Column("nonce",         sa.String(255),  nullable=True),
        sa.Column("provider",      sa.String(64),   nullable=True),
        sa.Column("used_at",       sa.DateTime(),   nullable=True),
        sa.Column("created_at",    sa.DateTime(),   nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("expires_at",    sa.DateTime(),   nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_oauth2_sessions_state",    "oauth2_sessions", ["state"])
    op.create_index("ix_oauth2_sessions_expires",  "oauth2_sessions", ["expires_at"])

    # ── Extend users table ─────────────────────────────────────────────────
    try:
        op.add_column("users", sa.Column("mfa_enrolled",        sa.Boolean(),  nullable=True, server_default="0"))
        op.add_column("users", sa.Column("last_mfa_verified_at", sa.DateTime(), nullable=True))
        op.add_column("users", sa.Column("auth_provider",       sa.String(64), nullable=True))  # supabase, google, github
        op.add_column("users", sa.Column("last_login_at",       sa.DateTime(), nullable=True))
        op.add_column("users", sa.Column("login_count",         sa.Integer(),  nullable=True, server_default="0"))
    except Exception:
        pass   # Columns may already exist in SQLite dev DB


def downgrade() -> None:
    bind = op.get_bind()
    is_pg = _is_postgres(bind)

    if is_pg:
        op.execute("DROP TRIGGER IF EXISTS trg_auth_events_immutable ON auth_events;")
        op.execute("DROP FUNCTION IF EXISTS fn_auth_events_immutable();")

    op.drop_index("ix_oauth2_sessions_expires", "oauth2_sessions")
    op.drop_index("ix_oauth2_sessions_state",   "oauth2_sessions")
    op.drop_table("oauth2_sessions")

    op.drop_index("ix_auth_events_event_type",  "auth_events")
    op.drop_index("ix_auth_events_created_at",  "auth_events")
    op.drop_index("ix_auth_events_user_id",     "auth_events")
    op.drop_table("auth_events")

    op.drop_table("user_mfa_config")
