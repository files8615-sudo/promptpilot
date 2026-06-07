"""
Beta Program SQL Schema
"""

CREATE_BETA_TABLES = """
CREATE TABLE IF NOT EXISTS beta_invites (
    id                  BIGSERIAL PRIMARY KEY,
    org_id              TEXT        NOT NULL,
    cohort              TEXT        NOT NULL DEFAULT 'wave_1',
    invited_by          TEXT        NOT NULL,
    accepting_user_id   TEXT,
    token               TEXT        NOT NULL,
    status              TEXT        NOT NULL DEFAULT 'pending',
    max_users           INTEGER     NOT NULL DEFAULT 10,
    throttle_rpm        INTEGER     NOT NULL DEFAULT 60,
    feature_flags       JSONB       NOT NULL DEFAULT '{}',
    notes               TEXT        NOT NULL DEFAULT '',
    onboarded_at        TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_beta_invites_org ON beta_invites(org_id);
CREATE INDEX IF NOT EXISTS ix_beta_invites_cohort ON beta_invites(cohort, status);
CREATE INDEX IF NOT EXISTS ix_beta_invites_token ON beta_invites(token);

CREATE TABLE IF NOT EXISTS beta_feedback (
    id          BIGSERIAL PRIMARY KEY,
    org_id      TEXT    NOT NULL,
    user_id     TEXT    NOT NULL,
    rating      INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
    category    TEXT    NOT NULL,
    message     TEXT    NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_beta_feedback_org ON beta_feedback(org_id, created_at DESC);

CREATE TABLE IF NOT EXISTS beta_audit_log (
    id          BIGSERIAL PRIMARY KEY,
    org_id      TEXT    NOT NULL,
    event       TEXT    NOT NULL,
    data        JSONB   NOT NULL DEFAULT '{}',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_beta_audit_org ON beta_audit_log(org_id, created_at DESC);
"""
