"""
Financial Reports SQL schema + router
"""

CREATE_FINANCIAL_REPORTING_TABLES = """
CREATE TABLE IF NOT EXISTS financial_reports (
    id           BIGSERIAL PRIMARY KEY,
    report_date  DATE        NOT NULL,
    report_type  TEXT        NOT NULL,
    data         JSONB       NOT NULL DEFAULT '{}',
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_financial_reports
    ON financial_reports(report_date, report_type);

CREATE TABLE IF NOT EXISTS reconciliation_audit (
    id BIGSERIAL PRIMARY KEY,
    user_id TEXT NOT NULL,
    wallet_cached_balance NUMERIC(18,6) NOT NULL,
    energy_ledger_sum NUMERIC(18,6) NOT NULL,
    reserved_balance NUMERIC(18,6) NOT NULL,
    drift NUMERIC(18,6) NOT NULL,
    is_drifted BOOLEAN NOT NULL,
    checked_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_reconciliation_audit_date 
    ON reconciliation_audit(checked_at);
"""
