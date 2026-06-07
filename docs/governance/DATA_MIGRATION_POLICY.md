# Data Migration Policy

Data migrations are the highest-risk operations in the Prompt Intelligence platform. Dropping a column or locking a table during a migration can cause cascading API timeouts and catastrophic SLA breaches for enterprise customers.

All schema changes **MUST** follow the **Expand and Contract (Parallel Change)** pattern to guarantee zero-downtime deployments.

## The Expand and Contract Protocol

You may **NEVER** rename or drop a column in a single deployment.

### Phase 1: Expand (Release N)
1. Add the new column (or table) to the database. Make it nullable or give it a default value.
2. Deploy the application code.
3. The application now writes to **both** the old column and the new column, but reads only from the old column.
4. Run a background script to backfill existing data from the old column into the new column.

### Phase 2: Migrate (Release N+1)
1. Deploy new application code that reads from the **new** column instead of the old column.
2. The application continues to write to both columns (in case of a rollback).

### Phase 3: Contract (Release N+2)
1. Deploy new application code that completely stops writing to the old column.
2. Only after this release has soaked in production for 7 days, you may write a migration to physically `DROP` the old column from the database.

## Governance Enforcement
- Any Pull Request containing an Alembic migration that uses `op.drop_column` or `op.alter_column` (to rename/change type) without prior Expand phases will be **automatically rejected** by the `@prompt-intel/platform-architects` team.
- Migrations must be completely decoupled from application startups. Do not run migrations inside Kubernetes init-containers that block Pod readiness.
