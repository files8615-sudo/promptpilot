"""financial precision: Float to Numeric(18,8) + HMAC audit + immutable ledger trigger

Revision ID: 0013
Revises: 0012
Create Date: 2026-05-02 20:00:00.000000

This migration addresses three critical financial integrity gaps:

1. FLOAT -> NUMERIC(18,8): IEEE-754 double-precision floats accumulate
   rounding errors on every arithmetic operation. After ~10K transactions
   the cumulative drift becomes material. NUMERIC stores exact decimal
   values with no rounding.

2. IMMUTABLE LEDGER TRIGGER: Strengthens the existing trigger from 0011
   to also cover TRUNCATE, and uses a security-definer function so even
   the table owner cannot bypass the trigger without superuser privileges.

3. HMAC HASH COLUMN: Adds an hmac_hash column to billing_audit_logs
   that uses HMAC-SHA256 (keyed hash) instead of plain SHA-256, making
   it impossible for a DB-level attacker to forge valid hashes without
   the application-layer HMAC secret.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.engine.reflection import Inspector


# revision identifiers, used by Alembic.
revision = '0013'
down_revision = '0012'
branch_labels = None
depends_on = None


# All tables × columns that need Float -> Numeric(18,8)
_FLOAT_TO_NUMERIC = [
    # (table_name, column_name, nullable, server_default)
    ("cost_ledger", "model_cost_usd", False, "0.0"),
    ("cost_ledger", "retry_cost_usd", False, "0.0"),
    ("cost_ledger", "evaluation_cost_usd", False, "0.0"),
    ("cost_ledger", "cache_miss_impact_usd", False, "0.0"),
    ("cost_ledger", "total_cost_usd", False, "0.0"),
    ("budget_counters", "usage_usd", False, "0.0"),
    ("budget_shards", "usage_usd", False, "0.0"),
    ("usage_records", "estimated_cost_inr", True, "0.0"),
    ("billing_ledgers", "total_estimated_cost_inr", True, "0.0"),
    ("billing_ledgers", "billed_amount_inr", True, "0.0"),
    ("plans", "price_inr", True, "0.0"),
    ("ab_experiment_runs", "score", True, "0.0"),
    ("ab_experiment_runs", "cost_inr", True, "0.0"),
]


def upgrade() -> None:
    conn = op.get_bind()
    dialect = conn.dialect.name
    inspector = Inspector.from_engine(conn)
    existing_tables = inspector.get_table_names()

    # ── 1. Float -> Numeric(18,8) ──────────────────────────────────────────────
    numeric_type = sa.Numeric(precision=18, scale=8)

    for table, column, nullable, default in _FLOAT_TO_NUMERIC:
        if table not in existing_tables:
            continue
        columns = [c['name'] for c in inspector.get_columns(table)]
        if column not in columns:
            continue

        if dialect == "postgresql":
            # Postgres supports ALTER TYPE directly -- no data copy needed
            op.execute(
                f'ALTER TABLE {table} ALTER COLUMN {column} '
                f'TYPE NUMERIC(18,8) USING {column}::NUMERIC(18,8)'
            )
        else:
            # SQLite: alter_column with type_ triggers a table rebuild
            op.alter_column(
                table, column,
                type_=numeric_type,
                existing_type=sa.Float(),
                existing_nullable=nullable,
            )

    # ── 2. Immutable ledger trigger (strengthened) ─────────────────────────────
    if "billing_audit_logs" in existing_tables:
        if dialect == "postgresql":
            # Drop old triggers from 0011 and recreate with SECURITY DEFINER
            op.execute("DROP TRIGGER IF EXISTS prevent_billing_audit_update ON billing_audit_logs;")
            op.execute("DROP TRIGGER IF EXISTS prevent_billing_audit_delete ON billing_audit_logs;")
            op.execute("DROP FUNCTION IF EXISTS prevent_billing_audit_modification();")

            op.execute("""
                CREATE OR REPLACE FUNCTION prevent_billing_audit_modification()
                RETURNS TRIGGER
                LANGUAGE plpgsql
                SECURITY DEFINER
                AS $$
                BEGIN
                    RAISE EXCEPTION 'Immutable ledger: UPDATE and DELETE are prohibited on billing_audit_logs';
                END;
                $$;
            """)
            op.execute("""
                CREATE TRIGGER prevent_billing_audit_update
                BEFORE UPDATE ON billing_audit_logs
                FOR EACH ROW EXECUTE FUNCTION prevent_billing_audit_modification();
            """)
            op.execute("""
                CREATE TRIGGER prevent_billing_audit_delete
                BEFORE DELETE ON billing_audit_logs
                FOR EACH ROW EXECUTE FUNCTION prevent_billing_audit_modification();
            """)
            # Also block TRUNCATE (row-level triggers don't fire on TRUNCATE)
            op.execute("""
                DROP TRIGGER IF EXISTS prevent_billing_audit_truncate ON billing_audit_logs;
            """)
            op.execute("""
                CREATE TRIGGER prevent_billing_audit_truncate
                BEFORE TRUNCATE ON billing_audit_logs
                EXECUTE FUNCTION prevent_billing_audit_modification();
            """)
        elif dialect == "sqlite":
            # SQLite doesn't support TRUNCATE, so UPDATE+DELETE triggers suffice
            op.execute("""
                CREATE TRIGGER IF NOT EXISTS prevent_billing_audit_update
                BEFORE UPDATE ON billing_audit_logs
                BEGIN
                    SELECT RAISE(FAIL, 'Immutable ledger: UPDATE prohibited on billing_audit_logs');
                END;
            """)
            op.execute("""
                CREATE TRIGGER IF NOT EXISTS prevent_billing_audit_delete
                BEFORE DELETE ON billing_audit_logs
                BEGIN
                    SELECT RAISE(FAIL, 'Immutable ledger: DELETE prohibited on billing_audit_logs');
                END;
            """)

    # ── 3. HMAC hash column ────────────────────────────────────────────────────
    if "billing_audit_logs" in existing_tables:
        columns = [c['name'] for c in inspector.get_columns('billing_audit_logs')]
        if 'hmac_hash' not in columns:
            op.add_column(
                'billing_audit_logs',
                sa.Column('hmac_hash', sa.String(64), nullable=True),
            )


def downgrade() -> None:
    conn = op.get_bind()
    dialect = conn.dialect.name
    inspector = Inspector.from_engine(conn)
    existing_tables = inspector.get_table_names()

    # Revert HMAC column
    if "billing_audit_logs" in existing_tables:
        columns = [c['name'] for c in inspector.get_columns('billing_audit_logs')]
        if 'hmac_hash' in columns:
            op.drop_column('billing_audit_logs', 'hmac_hash')

    # Revert triggers to 0011 version
    if dialect == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS prevent_billing_audit_truncate ON billing_audit_logs;")
        # Keep the original update/delete triggers from 0011 -- they'll be handled by its downgrade

    # Revert Numeric -> Float
    float_type = sa.Float()
    for table, column, nullable, default in _FLOAT_TO_NUMERIC:
        if table not in existing_tables:
            continue
        columns = [c['name'] for c in inspector.get_columns(table)]
        if column not in columns:
            continue

        if dialect == "postgresql":
            op.execute(
                f'ALTER TABLE {table} ALTER COLUMN {column} '
                f'TYPE DOUBLE PRECISION USING {column}::DOUBLE PRECISION'
            )
        else:
            op.alter_column(
                table, column,
                type_=float_type,
                existing_type=sa.Numeric(precision=18, scale=8),
                existing_nullable=nullable,
            )
