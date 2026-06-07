-- ============================================================
-- Cost Intelligence SQL Materialized Views
-- All views are CONCURRENT-refreshable (require unique index)
-- ============================================================

-- ── cost_records base table ─────────────────────────────────
CREATE TABLE IF NOT EXISTS cost_records (
    id              BIGSERIAL PRIMARY KEY,
    request_id      TEXT        NOT NULL,
    org_id          TEXT        NOT NULL,
    user_id         TEXT        NOT NULL,
    provider        TEXT        NOT NULL,
    model           TEXT        NOT NULL,
    tier            TEXT        NOT NULL DEFAULT 'standard',
    input_tokens    INTEGER     NOT NULL DEFAULT 0,
    output_tokens   INTEGER     NOT NULL DEFAULT 0,
    provider_cost_usd NUMERIC(18,8) NOT NULL DEFAULT 0,
    revenue_usd     NUMERIC(18,8) NOT NULL DEFAULT 0,
    profit_usd      NUMERIC(18,8) NOT NULL DEFAULT 0,
    margin_pct      NUMERIC(8,4) NOT NULL DEFAULT 0,
    cache_hit       BOOLEAN     NOT NULL DEFAULT FALSE,
    cache_tier      TEXT        NOT NULL DEFAULT 'none',
    routing_downgrade BOOLEAN   NOT NULL DEFAULT FALSE,
    from_model      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_cost_records_request_id ON cost_records(request_id);
CREATE INDEX IF NOT EXISTS ix_cost_records_org_created ON cost_records(org_id, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_cost_records_provider_model ON cost_records(provider, model, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_cost_records_created ON cost_records(created_at DESC);

-- ── MV: org daily costs ─────────────────────────────────────
CREATE MATERIALIZED VIEW IF NOT EXISTS mv_org_daily_costs AS
SELECT
    DATE(created_at)               AS day,
    org_id,
    COUNT(*)                       AS requests,
    SUM(revenue_usd)               AS revenue_usd,
    SUM(provider_cost_usd)         AS cost_usd,
    SUM(profit_usd)                AS profit_usd,
    AVG(margin_pct)                AS avg_margin_pct,
    SUM(input_tokens)              AS input_tokens,
    SUM(output_tokens)             AS output_tokens,
    COUNT(*) FILTER (WHERE cache_hit)   AS cache_hits,
    COUNT(*) FILTER (WHERE routing_downgrade) AS downgrades
FROM cost_records
GROUP BY DATE(created_at), org_id
WITH DATA;

CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_org_daily ON mv_org_daily_costs(day, org_id);

-- ── MV: provider margins ─────────────────────────────────────
CREATE MATERIALIZED VIEW IF NOT EXISTS mv_provider_margins AS
SELECT
    DATE(created_at)               AS day,
    provider,
    model,
    COUNT(*)                       AS requests,
    SUM(revenue_usd)               AS revenue_usd,
    SUM(provider_cost_usd)         AS cost_usd,
    SUM(profit_usd)                AS profit_usd,
    AVG(margin_pct)                AS avg_margin_pct,
    AVG(provider_cost_usd / NULLIF(output_tokens, 0)) AS cost_per_output_token
FROM cost_records
GROUP BY DATE(created_at), provider, model
WITH DATA;

CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_provider_margins ON mv_provider_margins(day, provider, model);

-- ── MV: cache savings daily ──────────────────────────────────
CREATE MATERIALIZED VIEW IF NOT EXISTS mv_cache_savings_daily AS
SELECT
    DATE(created_at)               AS day,
    org_id,
    cache_tier,
    COUNT(*) FILTER (WHERE cache_hit)    AS hits,
    COUNT(*) FILTER (WHERE NOT cache_hit) AS misses,
    SUM(provider_cost_usd) FILTER (WHERE cache_hit) AS cost_avoided_usd,
    SUM(provider_cost_usd)         AS total_cost_usd
FROM cost_records
GROUP BY DATE(created_at), org_id, cache_tier
WITH DATA;

CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_cache_savings ON mv_cache_savings_daily(day, org_id, cache_tier);

-- ── View: platform daily summary ─────────────────────────────
CREATE OR REPLACE VIEW v_platform_daily_summary AS
SELECT
    day,
    SUM(requests)      AS total_requests,
    SUM(revenue_usd)   AS total_revenue,
    SUM(cost_usd)      AS total_cost,
    SUM(profit_usd)    AS total_profit,
    CASE WHEN SUM(revenue_usd) > 0
         THEN SUM(profit_usd) / SUM(revenue_usd) * 100 ELSE 0
    END                AS gross_margin_pct,
    SUM(cache_hits)    AS total_cache_hits,
    SUM(downgrades)    AS total_downgrades
FROM mv_org_daily_costs
GROUP BY day
ORDER BY day DESC;
