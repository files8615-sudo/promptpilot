-- Row-Level Security (RLS) policies for multi-tenant isolation
-- Usage: review and run against your production database. This file
-- creates a session-local setting `app.current_tenant` and policies that
-- restrict reads/writes to rows whose tenant_id matches that setting.

-- Note: This script assumes `tenant_id` is stored as TEXT/UUID string in tables.

-- Helper: ensure the GUC exists by setting it at session time.
-- Example: SET LOCAL app.current_tenant = '00000000-0000-0000-0000-000000000000';

-- For each tenant-scoped table, enable RLS and add policies.
-- Replace the table names below with your actual tables.

DO $$
BEGIN
    -- Create extension for uuid generation if needed
    IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pgcrypto') THEN
        -- CREATE EXTENSION pgcrypto; -- enable if required
        NULL;
    END IF;
END$$;

-- Generic function to ensure a policy is created for a table
-- It uses current_setting('app.current_tenant') to compare tenant_id.

-- Example tables:
-- prompt_analyses, user_feedbacks, organizations, workspaces, subscriptions, usage_records

-- Enable RLS and create policy for a list of tables
\set tenant_tables 'prompt_analyses,user_feedbacks,organizations,workspaces,subscriptions,usage_records,ab_experiments,ab_experiment_runs,cost_ledger,audit_logs'

-- Loop and apply
DO $$
DECLARE
    tbl text;
BEGIN
    FOR tbl IN SELECT unnest(string_to_array(:'tenant_tables', ',')) LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', tbl);
        -- Revoke default public privileges for safety
        EXECUTE format('REVOKE ALL ON %I FROM PUBLIC', tbl);

        -- Create USING policy to restrict SELECT/UPDATE/DELETE
        EXECUTE format($fmt$
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_policies WHERE tablename = '%1$s' AND policyname = 'tenant_isolation'
                ) THEN
                    EXECUTE 'CREATE POLICY tenant_isolation ON %1$I USING (tenant_id = current_setting(''app.current_tenant'')::text) WITH CHECK (tenant_id = current_setting(''app.current_tenant'')::text)';
                END IF;
            END$$;
        $fmt$, tbl);
    END LOOP;
END$$;

-- NOTE: For schema migration tools (alembic), prefer to create columns and policies as part of a migration,
-- and ensure application sets `app.current_tenant` at the start of each transaction (e.g., via SET LOCAL).
