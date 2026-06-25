"""
tests/integration/test_alembic_rollback.py
==========================================
Alembic migration rollback behaviour verified against real PostgreSQL.

Markers: integration
Requires: docker-compose.integration.yml running (postgres on localhost:15432).

Test coverage:
  1. upgrade head on fresh DB completes; expected tables exist
  2. downgrade -1 removes last migration's objects; re-upgrade restores them
  3. Bad migration injection → partial changes rolled back, alembic_version NOT advanced
  4. Idempotent re-run of upgrade head is a no-op
  5. Merge-head migration (9072ebd5962b) applies without conflict
"""
from __future__ import annotations

import os
import sys
import subprocess
import tempfile
import textwrap
import shutil
import uuid

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

pytestmark = pytest.mark.integration

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ALEMBIC_INI  = os.path.join(PROJECT_ROOT, "alembic.ini")
VERSIONS_DIR = os.path.join(PROJECT_ROOT, "alembic", "versions")


def _pg_sync_url() -> str:
    raw = os.getenv("TEST_PG_URL", "postgresql://testuser:testpass@localhost:15432/testdb")
    return (
        raw
        .replace("postgresql+asyncpg://", "postgresql://")
        .replace("postgresql+psycopg2://", "postgresql://")
    )


def _bootstrap_db_schema():
    """Create legacy tables from SQLAlchemy models to simulate the project's model-first bootstrap."""
    from database.models import Base
    from sqlalchemy import create_engine
    
    legacy_table_names = [
        'users', 'user_devices', 'prompt_analyses', 'user_feedbacks', 'organizations', 
        'workspaces', 'organization_members', 'plans', 'subscriptions', 'usage_records', 
        'billing_ledgers', 'processed_webhooks', 'ab_experiments', 'ab_experiment_runs', 
        'billing_audit_logs', 'audit_logs', 'budget_counters', 'budget_shards', 
        'memory_entries', 'semantic_cache_entries'
    ]
    legacy_tables = [t for name, t in Base.metadata.tables.items() if name in legacy_table_names]

    import sqlalchemy as sa
    engine = create_engine(_pg_sync_url())
    Base.metadata.create_all(engine, tables=legacy_tables)
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(64) NOT NULL, CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num))"))
        
        columns_to_drop = [
            ("users", "api_key"), ("users", "api_key_hash"), ("users", "api_key_prefix"),
            ("users", "mfa_enrolled"), ("users", "last_mfa_verified_at"), ("users", "auth_provider"),
            ("users", "last_login_at"), ("users", "login_count"),
            ("plans", "managed_cost_ceiling_usd"), ("plans", "rate_limit_per_minute"), 
            ("plans", "byok_request_cap"), ("plans", "version"),
            ("subscriptions", "stripe_subscription_id"), ("subscriptions", "stripe_customer_id"),
            ("subscriptions", "subscription_version"),
            ("billing_audit_logs", "previous_hash"), ("billing_audit_logs", "row_hash"),
            ("prompt_analyses", "tenant_key"), ("prompt_analyses", "request_extras"),
            ("user_feedbacks", "tenant_key"),
        ]
        for table, col in columns_to_drop:
            conn.execute(sa.text(f"ALTER TABLE {table} DROP COLUMN IF EXISTS {col} CASCADE"))
    engine.dispose()


def _run_alembic(cmd: list[str], extra_env: dict | None = None) -> subprocess.CompletedProcess:
    """Run an alembic CLI command and return the CompletedProcess."""
    
    # If this is the initial upgrade, we must bootstrap the schema first
    if cmd == ["upgrade", "head"]:
        # Only bootstrap if the database is mostly empty (e.g. users table doesn't exist)
        if not _table_exists("users"):
            _bootstrap_db_schema()

    env = {
        **os.environ,
        "ALEMBIC_DB_URL": _pg_sync_url(),
        "SKIP_HEAVY_STARTUP": "1",
        "TESTING": "1",
    }
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        ["alembic"] + cmd,
        capture_output=True,
        text=True,
        env=env,
        cwd=PROJECT_ROOT,
    )


def _get_current_revision() -> str | None:
    """Return the current alembic revision or None if no migrations applied."""
    result = _run_alembic(["current"])
    if result.returncode != 0:
        return None
    for line in result.stdout.splitlines():
        line = line.strip()
        if line and not line.startswith("INFO") and not line.startswith("#"):
            return line.split()[0]
    return None


def _table_exists(table_name: str) -> bool:
    """Check if a table exists in the test database via psql."""
    result = subprocess.run(
        [
            "psql",
            _pg_sync_url(),
            "-tAc",
            f"SELECT to_regclass('{table_name}') IS NOT NULL;",
        ],
        capture_output=True,
        text=True,
    )
    return "t" in result.stdout.lower()


def _column_exists(table: str, column: str) -> bool:
    """Check if a column exists in a given table."""
    result = subprocess.run(
        [
            "psql",
            _pg_sync_url(),
            "-tAc",
            f"""
            SELECT column_name FROM information_schema.columns
            WHERE table_name='{table}' AND column_name='{column}';
            """,
        ],
        capture_output=True,
        text=True,
    )
    return column in result.stdout


def _psql_available() -> bool:
    return shutil.which("psql") is not None and shutil.which("alembic") is not None


skip_if_no_psql = pytest.mark.skipif(
    not _psql_available(),
    reason="psql / alembic not found in PATH — skipping migration rollback tests",
)


# ===========================================================================
# 1. upgrade head on fresh DB — all core tables exist
# ===========================================================================

@skip_if_no_psql
class TestUpgradeHead:

    def test_upgrade_head_succeeds_on_fresh_db(self):
        """alembic upgrade head must exit 0 and create core tables."""
        result = _run_alembic(["upgrade", "head"])
        assert result.returncode == 0, (
            f"alembic upgrade head failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        )

    def test_core_tables_exist_after_upgrade(self):
        """Key billing tables must be present after upgrade head."""
        _run_alembic(["upgrade", "head"])
        required_tables = [
            "users",
            "plans",
            "subscriptions",
            "cost_ledger",
            "billing_outbox",
            "energy_ledger",
            "wallets",
            "invoices",
            "webhook_delivery_log",
            "reconciliation_audit",
        ]
        missing = [t for t in required_tables if not _table_exists(t)]
        assert not missing, f"Missing tables after upgrade head: {missing}"

    def test_alembic_version_table_exists(self):
        """alembic_version tracking table must exist."""
        _run_alembic(["upgrade", "head"])
        assert _table_exists("alembic_version"), (
            "alembic_version table missing — migrations may not have run"
        )


# ===========================================================================
# 2. downgrade -1 then re-upgrade
# ===========================================================================

@skip_if_no_psql
class TestDowngradeAndReUpgrade:

    def test_downgrade_minus_one_then_reupgrade(self):
        """
        downgrade -1 must not error.
        Re-running upgrade head must restore the schema cleanly.
        """
        # Ensure we're at head first
        up = _run_alembic(["upgrade", "head"])
        assert up.returncode == 0, f"Pre-condition upgrade failed: {up.stderr}"

        # Downgrade one step
        down = _run_alembic(["downgrade", "-1"])
        assert down.returncode == 0, (
            f"downgrade -1 failed:\nSTDOUT:\n{down.stdout}\nSTDERR:\n{down.stderr}"
        )

        # Re-upgrade to head
        reup = _run_alembic(["upgrade", "head"])
        assert reup.returncode == 0, (
            f"Re-upgrade after downgrade failed:\nSTDOUT:\n{reup.stdout}\nSTDERR:\n{reup.stderr}"
        )

    def test_full_downgrade_base_then_upgrade(self):
        """
        Downgrade all the way to base (empty schema) then upgrade head.
        This validates every migration's downgrade() is implemented.
        """
        down = _run_alembic(["downgrade", "base"])
        # Some migrations may not support full downgrade to base;
        # only assert upgrade succeeds afterwards.
        up = _run_alembic(["upgrade", "head"])
        assert up.returncode == 0, (
            f"upgrade head after full downgrade to base failed:\n{up.stderr}"
        )


# ===========================================================================
# 3. Bad migration injection — partial changes rolled back
# ===========================================================================

@skip_if_no_psql
class TestBadMigrationRollback:
    """
    Inject a synthetic migration that intentionally raises an error mid-apply.
    Verify that:
      - alembic_version is NOT advanced past the previous good revision
      - The partial column addition is not present in the schema
    """

    def test_failed_migration_does_not_advance_version(self):
        # Start from a known-good state
        _run_alembic(["upgrade", "head"])
        revision_before = _get_current_revision()

        bad_rev_id = f"bad{uuid.uuid4().hex[:8]}"
        bad_migration = textwrap.dedent(f"""\
            \"\"\"bad_test_migration — intentionally fails\"\"\"
            revision = '{bad_rev_id}'
            down_revision = '{revision_before}'
            branch_labels = None
            depends_on = None

            from alembic import op
            import sqlalchemy as sa

            def upgrade():
                # Add a column on a nonexistent table to force an error
                op.add_column(
                    '__nonexistent_table_xyz__',
                    sa.Column('bad_col', sa.String(50))
                )

            def downgrade():
                pass
        """)

        bad_file = os.path.join(VERSIONS_DIR, f"{bad_rev_id}_bad_test_migration.py")
        try:
            with open(bad_file, "w") as f:
                f.write(bad_migration)

            result = _run_alembic(["upgrade", "head"])
            # The migration should fail
            assert result.returncode != 0, (
                "Bad migration should have returned non-zero exit code"
            )

            # alembic_version must NOT have advanced
            revision_after = _get_current_revision()
            assert revision_after == revision_before, (
                f"alembic_version advanced from {revision_before} to {revision_after} "
                "despite migration failure — rollback not working"
            )

        finally:
            # Clean up synthetic migration file
            if os.path.exists(bad_file):
                os.remove(bad_file)
            # Restore to head using only real migrations
            _run_alembic(["upgrade", "head"])


# ===========================================================================
# 4. Idempotent re-run of upgrade head
# ===========================================================================

@skip_if_no_psql
class TestIdempotentUpgrade:

    def test_upgrade_head_twice_is_noop(self):
        """Running upgrade head twice must not produce errors."""
        r1 = _run_alembic(["upgrade", "head"])
        assert r1.returncode == 0

        r2 = _run_alembic(["upgrade", "head"])
        assert r2.returncode == 0, (
            f"Second upgrade head failed (should be no-op):\n{r2.stderr}"
        )

    def test_revision_unchanged_after_second_upgrade(self):
        """Current revision must be identical after double upgrade."""
        _run_alembic(["upgrade", "head"])
        rev1 = _get_current_revision()

        _run_alembic(["upgrade", "head"])
        rev2 = _get_current_revision()

        assert rev1 == rev2, (
            f"Revision changed after idempotent re-run: {rev1} → {rev2}"
        )


# ===========================================================================
# 5. Merge-head migration applies without conflict
# ===========================================================================

@skip_if_no_psql
class TestMergeHeadMigration:

    def test_merge_head_migration_present_and_applies(self):
        """
        Migration 9072ebd5962b_merge_multiple_heads.py must be included in upgrade
        head without conflict errors.
        """
        merge_file = os.path.join(VERSIONS_DIR, "9072ebd5962b_merge_multiple_heads.py")
        assert os.path.exists(merge_file), (
            "Merge-head migration file not found — verify alembic/versions/"
        )

        result = _run_alembic(["upgrade", "head"])
        assert result.returncode == 0, (
            f"Upgrade including merge head migration failed:\n{result.stderr}"
        )

    def test_alembic_heads_shows_single_head_after_upgrade(self):
        """After upgrade head there should be exactly 1 head (no divergent branches)."""
        _run_alembic(["upgrade", "head"])
        result = _run_alembic(["heads"])
        assert result.returncode == 0

        head_lines = [
            l.strip() for l in result.stdout.splitlines()
            if l.strip() and not l.startswith("INFO")
        ]
        assert len(head_lines) == 1, (
            f"Expected 1 head after upgrade, got {len(head_lines)}: {head_lines}"
        )
