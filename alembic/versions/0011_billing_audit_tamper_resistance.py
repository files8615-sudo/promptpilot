"""billing audit tamper resistance

Revision ID: 0011
Revises: 0010
Create Date: 2026-05-01 21:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.engine.reflection import Inspector


# revision identifiers, used by Alembic.
revision = '0011'
down_revision = '0010_billing_hardening'
branch_labels = None
depends_on = None

def upgrade() -> None:
    conn = op.get_bind()
    inspector = Inspector.from_engine(conn)
    columns = [c['name'] for c in inspector.get_columns('billing_audit_logs')]
    
    if 'previous_hash' not in columns:
        op.add_column('billing_audit_logs', sa.Column('previous_hash', sa.String(64), nullable=True, server_default='GENESIS'))
    if 'row_hash' not in columns:
        op.add_column('billing_audit_logs', sa.Column('row_hash', sa.String(64), nullable=True))
        
    # trigger
    if conn.dialect.name == 'sqlite':
        op.execute("""
            CREATE TRIGGER IF NOT EXISTS prevent_billing_audit_update
            BEFORE UPDATE ON billing_audit_logs
            BEGIN
                SELECT RAISE(FAIL, 'TAMPER_EVIDENT_AUDIT_LOG_CANNOT_BE_UPDATED');
            END;
        """)
        op.execute("""
            CREATE TRIGGER IF NOT EXISTS prevent_billing_audit_delete
            BEFORE DELETE ON billing_audit_logs
            BEGIN
                SELECT RAISE(FAIL, 'TAMPER_EVIDENT_AUDIT_LOG_CANNOT_BE_DELETED');
            END;
        """)
    elif conn.dialect.name == 'postgresql':
        op.execute("""
            CREATE OR REPLACE FUNCTION prevent_billing_audit_modification()
            RETURNS TRIGGER AS $$
            BEGIN
                RAISE EXCEPTION 'TAMPER_EVIDENT_AUDIT_LOG_CANNOT_BE_MODIFIED';
            END;
            $$ LANGUAGE plpgsql;
        """)
        op.execute("""
            DROP TRIGGER IF EXISTS prevent_billing_audit_update ON billing_audit_logs;
            CREATE TRIGGER prevent_billing_audit_update
            BEFORE UPDATE ON billing_audit_logs
            FOR EACH ROW EXECUTE FUNCTION prevent_billing_audit_modification();
        """)
        op.execute("""
            DROP TRIGGER IF EXISTS prevent_billing_audit_delete ON billing_audit_logs;
            CREATE TRIGGER prevent_billing_audit_delete
            BEFORE DELETE ON billing_audit_logs
            FOR EACH ROW EXECUTE FUNCTION prevent_billing_audit_modification();
        """)


def downgrade() -> None:
    conn = op.get_bind()
    if conn.dialect.name == 'sqlite':
        op.execute("DROP TRIGGER IF EXISTS prevent_billing_audit_update;")
        op.execute("DROP TRIGGER IF EXISTS prevent_billing_audit_delete;")
    elif conn.dialect.name == 'postgresql':
        op.execute("DROP TRIGGER IF EXISTS prevent_billing_audit_update ON billing_audit_logs;")
        op.execute("DROP TRIGGER IF EXISTS prevent_billing_audit_delete ON billing_audit_logs;")
        op.execute("DROP FUNCTION IF EXISTS prevent_billing_audit_modification();")

    op.drop_column('billing_audit_logs', 'row_hash')
    op.drop_column('billing_audit_logs', 'previous_hash')
