-- ============================================================
-- Financial Reporting SQL Schema (append-only)
-- ============================================================

CREATE TABLE IF NOT EXISTS financial_reports (
    id           BIGSERIAL PRIMARY KEY,
    report_date  DATE        NOT NULL,
    report_type  TEXT        NOT NULL,
    data         JSONB       NOT NULL DEFAULT '{}',
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_financial_reports ON financial_reports(report_date, report_type);

-- ============================================================
-- Provider Benchmarking Schema
-- ============================================================

CREATE TABLE IF NOT EXISTS provider_call_records (
    id           BIGSERIAL PRIMARY KEY,
    record_id    TEXT        NOT NULL,
    provider     TEXT        NOT NULL,
    model        TEXT        NOT NULL,
    region       TEXT        NOT NULL DEFAULT 'us-east-1',
    latency_ms   NUMERIC(10,2) NOT NULL,
    success      BOOLEAN     NOT NULL DEFAULT TRUE,
    error_type   TEXT,
    input_tokens INTEGER     NOT NULL DEFAULT 0,
    output_tokens INTEGER    NOT NULL DEFAULT 0,
    cost_usd     NUMERIC(18,8) NOT NULL DEFAULT 0,
    quality_score NUMERIC(4,3),
    was_retry    BOOLEAN     NOT NULL DEFAULT FALSE,
    was_failover BOOLEAN     NOT NULL DEFAULT FALSE,
    cache_used   BOOLEAN     NOT NULL DEFAULT FALSE,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_provider_call_records ON provider_call_records(record_id);
CREATE INDEX IF NOT EXISTS ix_provider_calls_provider ON provider_call_records(provider, model, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_provider_calls_created ON provider_call_records(created_at DESC);

-- ============================================================
-- SLO Management Schema
-- ============================================================

CREATE TABLE IF NOT EXISTS slo_snapshots (
    id                          BIGSERIAL PRIMARY KEY,
    slo_name                    TEXT        NOT NULL,
    target_pct                  NUMERIC(8,4) NOT NULL,
    current_pct                 NUMERIC(8,4) NOT NULL,
    error_budget_remaining_pct  NUMERIC(8,2) NOT NULL,
    sla_compliant               BOOLEAN     NOT NULL DEFAULT TRUE,
    burn_rate_1h                NUMERIC(8,2) NOT NULL DEFAULT 0,
    burn_rate_6h                NUMERIC(8,2) NOT NULL DEFAULT 0,
    snapshot_at                 TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_slo_snapshots_name ON slo_snapshots(slo_name, snapshot_at DESC);

-- ============================================================
-- Game-Day Results Schema
-- ============================================================

CREATE TABLE IF NOT EXISTS game_day_results (
    id                  BIGSERIAL PRIMARY KEY,
    scenario            TEXT        NOT NULL,
    run_id              TEXT        NOT NULL,
    success             BOOLEAN     NOT NULL,
    inject_ms           NUMERIC(10,2) NOT NULL DEFAULT 0,
    detect_ms           NUMERIC(10,2) NOT NULL DEFAULT 0,
    recover_ms          NUMERIC(10,2) NOT NULL DEFAULT 0,
    validation_checks   JSONB       NOT NULL DEFAULT '[]',
    rollback_applied    BOOLEAN     NOT NULL DEFAULT FALSE,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_game_day_results_scenario ON game_day_results(scenario, created_at DESC);

-- ============================================================
-- Enterprise Ops Schema
-- ============================================================

CREATE TABLE IF NOT EXISTS enterprise_orgs (
    id                  BIGSERIAL PRIMARY KEY,
    org_id              TEXT        NOT NULL UNIQUE,
    org_name            TEXT        NOT NULL,
    plan                TEXT        NOT NULL,
    contract_value_usd  NUMERIC(12,2) NOT NULL DEFAULT 0,
    contract_months     INTEGER     NOT NULL DEFAULT 12,
    contract_end_at     TIMESTAMPTZ NOT NULL,
    owner_email         TEXT        NOT NULL,
    seat_count          INTEGER     NOT NULL DEFAULT 1,
    spend_limit_usd     NUMERIC(12,2),
    sla_tier            TEXT        NOT NULL DEFAULT 'standard',
    status              TEXT        NOT NULL DEFAULT 'active',
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS org_user_roles (
    id          BIGSERIAL PRIMARY KEY,
    org_id      TEXT        NOT NULL,
    user_id     TEXT        NOT NULL,
    role        TEXT        NOT NULL,
    granted_by  TEXT        NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_org_user_roles ON org_user_roles(org_id, user_id);

CREATE TABLE IF NOT EXISTS enterprise_audit_log (
    id          BIGSERIAL PRIMARY KEY,
    org_id      TEXT        NOT NULL,
    event       TEXT        NOT NULL,
    data        JSONB       NOT NULL DEFAULT '{}',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_enterprise_audit_org ON enterprise_audit_log(org_id, created_at DESC);

-- ============================================================
-- Wallet Snapshots (for SLO measurement)
-- ============================================================

CREATE TABLE IF NOT EXISTS wallet_snapshots (
    id          BIGSERIAL PRIMARY KEY,
    org_id      TEXT        NOT NULL,
    balance     NUMERIC(18,8) NOT NULL,
    snapshot_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_wallet_snapshots_org ON wallet_snapshots(org_id, snapshot_at DESC);
