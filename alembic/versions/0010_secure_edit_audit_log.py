"""
Alembic migration: create edit_audit_log table with immutability trigger.

Dialect-aware:
  - PostgreSQL: creates full table + plpgsql immutability trigger
  - SQLite:     creates table only (trigger enforced at application layer)

Run with:
    alembic upgrade head
"""
from alembic import op
import sqlalchemy as sa

revision = "0010_secure_edit_audit_log"
down_revision = "008fed7989e9"   # chains onto existing migration head
branch_labels = None
depends_on = None


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    op.create_table(
        "edit_audit_log",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("timestamp", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("user_id", sa.String(255), nullable=False),
        sa.Column("session_id", sa.String(255), nullable=False),
        sa.Column("proposal_id", sa.String(36), nullable=False, unique=True),
        sa.Column("tool_name", sa.String(64), nullable=False),
        sa.Column("target_path", sa.Text, nullable=False),
        sa.Column("diff_hash", sa.String(64), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("agent_trace_id", sa.String(255), nullable=True),
        sa.Column("risk_level", sa.String(16), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=True),
        sa.Column("ip_address", sa.String(64), nullable=True),
        sa.Column("user_agent", sa.Text, nullable=True),
        sa.CheckConstraint(
            "action IN ('PROPOSED','APPROVED','REJECTED','EXPIRED','ROLLED_BACK')",
            name="ck_edit_audit_log_action",
        ),
    )

    op.create_index("ix_audit_user_id", "edit_audit_log", ["user_id"])
    op.create_index("ix_audit_risk_action", "edit_audit_log", ["risk_level", "action"])

    # PostgreSQL-only: immutability trigger blocks UPDATE and DELETE
    if _is_postgres():
        op.execute("""
            CREATE OR REPLACE FUNCTION enforce_edit_audit_immutability()
            RETURNS TRIGGER AS $$
            BEGIN
                RAISE EXCEPTION
                    'edit_audit_log rows are immutable. Operation % denied on row id=%.',
                    TG_OP, OLD.id;
            END;
            $$ LANGUAGE plpgsql;
        """)
        op.execute("""
            CREATE TRIGGER trg_edit_audit_immutability
            BEFORE UPDATE OR DELETE ON edit_audit_log
            FOR EACH ROW EXECUTE FUNCTION enforce_edit_audit_immutability();
        """)


def downgrade() -> None:
    if _is_postgres():
        op.execute("DROP TRIGGER IF EXISTS trg_edit_audit_immutability ON edit_audit_log;")
        op.execute("DROP FUNCTION IF EXISTS enforce_edit_audit_immutability();")
    op.drop_table("edit_audit_log")
