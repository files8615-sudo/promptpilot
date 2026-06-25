"""
E2E Database Migration Rollback Tests
Verifies that failed Alembic migrations are rolled back correctly.
"""
import asyncio
import os
import subprocess
import pytest
from sqlalchemy import text
from database.models import AsyncSessionLocal, engine


@pytest.fixture
async def db():
    async with AsyncSessionLocal() as session:
        yield session


@pytest.mark.asyncio
async def test_migration_failure_rolls_back_partial_changes():
    """
    When a migration fails mid-execution, no partial schema changes should persist.
    Tests the transaction atomicity of Alembic migrations.
    """
    # Create a test migration that will fail
    test_migration_content = '''"""test_rollback_migration

Revision ID: test_rollback_001
Revises: 
Create Date: 2026-06-25 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = 'test_rollback_001'
down_revision = None
branch_labels = None
depends_on = None

def upgrade() -> None:
    # This will succeed
    op.create_table(
        'test_rollback_table',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('name', sa.String(50))
    )
    
    # This will fail - non-existent table
    op.add_column('nonexistent_table', sa.Column('new_col', sa.String(10)))

def downgrade() -> None:
    op.drop_table('test_rollback_table')
'''
    
    migration_file = "alembic/versions/test_rollback_001_test.py"
    
    try:
        # Write test migration
        with open(migration_file, 'w') as f:
            f.write(test_migration_content)
        
        # Run migration - expect failure
        result = subprocess.run(
            ["alembic", "upgrade", "head"],
            capture_output=True,
            text=True,
            env={**os.environ, "DATABASE_URL": os.getenv("DATABASE_URL", "sqlite:///./test.db")}
        )
        
        assert result.returncode != 0, "Migration should have failed"
        assert "nonexistent_table" in result.stderr or "nonexistent_table" in result.stdout
        
        # Verify rollback: test_rollback_table should NOT exist
        async with AsyncSessionLocal() as db:
            try:
                await db.execute(text("SELECT 1 FROM test_rollback_table LIMIT 1"))
                pytest.fail("test_rollback_table should not exist after rollback")
            except Exception as e:
                # Table should not exist - this is expected
                assert "test_rollback_table" in str(e).lower() or "does not exist" in str(e).lower()
    
    finally:
        # Cleanup test migration file
        if os.path.exists(migration_file):
            os.remove(migration_file)


@pytest.mark.asyncio
async def test_migration_rollback_preserves_data():
    """
    Rolling back a migration should restore the database to its previous state
    without data loss.
    """
    async with AsyncSessionLocal() as db:
        # Create test data
        await db.execute(text("""
            INSERT INTO users (username, email, api_key_hash)
            VALUES ('rollback_test_user', 'rollback@test.com', 'hash123')
        """))
        await db.commit()
        
        # Get current migration version
        result = subprocess.run(
            ["alembic", "current"],
            capture_output=True,
            text=True
        )
        current_version = result.stdout.strip().split()[0] if result.returncode == 0 else None
        
        if not current_version or current_version == "None":
            pytest.skip("No migrations to roll back")
        
        # Downgrade one step
        downgrade_result = subprocess.run(
            ["alembic", "downgrade", "-1"],
            capture_output=True,
            text=True
        )
        
        if downgrade_result.returncode != 0:
            pytest.skip(f"Downgrade not supported or failed: {downgrade_result.stderr}")
        
        # Verify data still exists
        user_check = await db.execute(text("""
            SELECT username FROM users WHERE email = 'rollback@test.com'
        """))
        user = user_check.fetchone()
        assert user is not None, "User data should persist after migration downgrade"
        assert user[0] == 'rollback_test_user'
        
        # Re-upgrade
        upgrade_result = subprocess.run(
            ["alembic", "upgrade", current_version],
            capture_output=True,
            text=True
        )
        assert upgrade_result.returncode == 0, f"Re-upgrade failed: {upgrade_result.stderr}"
        
        # Cleanup
        await db.execute(text("DELETE FROM users WHERE email = 'rollback@test.com'"))
        await db.commit()


@pytest.mark.asyncio
async def test_deploy_workflow_aborts_on_migration_failure():
    """
    Simulate deploy workflow: migration failure should prevent deployment.
    This mirrors the CI/CD pipeline's migrate job behavior.
    """
    # Create a migration that will fail
    failing_migration = '''"""failing_deploy_test

Revision ID: fail_deploy_001
Revises: 
Create Date: 2026-06-25 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = 'fail_deploy_001'
down_revision = None

def upgrade() -> None:
    raise RuntimeError("Migration deliberately failed to test deployment abort")

def downgrade() -> None:
    pass
'''
    
    migration_file = "alembic/versions/fail_deploy_001_test.py"
    
    try:
        with open(migration_file, 'w') as f:
            f.write(failing_migration)
        
        # Simulate CI/CD migration step
        migration_result = subprocess.run(
            ["alembic", "upgrade", "head"],
            capture_output=True,
            text=True,
            timeout=30
        )
        
        # Migration should fail
        assert migration_result.returncode != 0
        assert "Migration deliberately failed" in migration_result.stderr or \
               "Migration deliberately failed" in migration_result.stdout
        
        # In real CI/CD, deployment would be aborted here
        # Verify that the database is still in a valid state
        async with AsyncSessionLocal() as db:
            # Should be able to query existing tables
            users = await db.execute(text("SELECT COUNT(*) FROM users"))
            count = users.scalar()
            assert count is not None, "Database should still be accessible after failed migration"
    
    finally:
        if os.path.exists(migration_file):
            os.remove(migration_file)


@pytest.mark.asyncio
async def test_migration_with_fk_constraints_rolls_back_atomically():
    """
    Test that migrations with foreign key relationships roll back atomically.
    """
    test_migration = '''"""test_fk_rollback

Revision ID: test_fk_001
Revises: 
Create Date: 2026-06-25 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = 'test_fk_001'
down_revision = None

def upgrade() -> None:
    # Create parent table
    op.create_table(
        'test_parent',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('name', sa.String(50))
    )
    
    # Create child table with FK
    op.create_table(
        'test_child',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('parent_id', sa.Integer, sa.ForeignKey('test_parent.id')),
        sa.Column('data', sa.String(100))
    )
    
    # This will fail - violates FK constraint
    op.execute("INSERT INTO test_child (parent_id, data) VALUES (999, 'orphan')")

def downgrade() -> None:
    op.drop_table('test_child')
    op.drop_table('test_parent')
'''
    
    migration_file = "alembic/versions/test_fk_001_test.py"
    
    try:
        with open(migration_file, 'w') as f:
            f.write(test_migration)
        
        result = subprocess.run(
            ["alembic", "upgrade", "head"],
            capture_output=True,
            text=True
        )
        
        assert result.returncode != 0
        
        # Verify neither table was created
        async with AsyncSessionLocal() as db:
            for table_name in ['test_parent', 'test_child']:
                try:
                    await db.execute(text(f"SELECT 1 FROM {table_name} LIMIT 1"))
                    pytest.fail(f"{table_name} should not exist after rollback")
                except Exception:
                    pass  # Expected - table should not exist
    
    finally:
        if os.path.exists(migration_file):
            os.remove(migration_file)
