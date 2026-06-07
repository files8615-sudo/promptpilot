-- Migration to partition decision_provenance and telemetry_batches by created_at (RANGE)

-- We cannot simply ALTER a table to become partitioned in PostgreSQL.
-- We must create a new partitioned table, migrate data, and swap.
-- For the sake of standard setup SQL as requested:

-- 1. Rename existing tables
ALTER TABLE IF EXISTS decision_provenance RENAME TO decision_provenance_old;
ALTER TABLE IF EXISTS telemetry_batches RENAME TO telemetry_batches_old;

-- 2. Create partitioned tables
CREATE TABLE decision_provenance (
    id VARCHAR(36) NOT NULL,
    tenant_id VARCHAR(36) NOT NULL,
    request_id VARCHAR(36),
    decision_type VARCHAR(50),
    decision_data JSONB,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
) PARTITION BY RANGE (created_at);

CREATE TABLE telemetry_batches (
    id VARCHAR(36) NOT NULL,
    batch_id VARCHAR(36),
    tenant_id VARCHAR(36),
    org_id VARCHAR(36),
    event_type VARCHAR(50),
    event_payload JSONB,
    collected_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
) PARTITION BY RANGE (created_at);

-- 3. Create partitions for the current month (e.g., May 2026) and next month
CREATE TABLE decision_provenance_2026_05 PARTITION OF decision_provenance 
    FOR VALUES FROM ('2026-05-01') TO ('2026-06-01');

CREATE TABLE decision_provenance_2026_06 PARTITION OF decision_provenance 
    FOR VALUES FROM ('2026-06-01') TO ('2026-07-01');

CREATE TABLE telemetry_batches_2026_05 PARTITION OF telemetry_batches 
    FOR VALUES FROM ('2026-05-01') TO ('2026-06-01');

CREATE TABLE telemetry_batches_2026_06 PARTITION OF telemetry_batches 
    FOR VALUES FROM ('2026-06-01') TO ('2026-07-01');

-- 4. Create primary keys / indexes (if applicable, primary key must include partition key)
ALTER TABLE decision_provenance ADD PRIMARY KEY (id, created_at);
ALTER TABLE telemetry_batches ADD PRIMARY KEY (id, created_at);

-- Note: Data migration from _old tables would be done here:
-- INSERT INTO decision_provenance SELECT * FROM decision_provenance_old;
-- INSERT INTO telemetry_batches SELECT * FROM telemetry_batches_old;
