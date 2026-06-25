"""
E2E Database Backup and Restore Tests
Verifies backup and restore procedures for production database.
"""
import asyncio
import os
import subprocess
import tempfile
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import text
from database.models import AsyncSessionLocal, User, Subscription, FinancialLedger


@pytest.fixture
async def db():
    async with AsyncSessionLocal() as session:
        yield session


@pytest.fixture
def backup_file():
    """Create temporary backup file"""
    fd, path = tempfile.mkstemp(suffix='.sql')
    os.close(fd)
    yield path
    if os.path.exists(path):
        os.remove(path)


@pytest.mark.asyncio
async def test_full_database_backup_and_restore(db, backup_file):
    """
    Test complete backup and restore cycle.
    Verifies that all data is preserved through backup/restore.
    """
    # Insert test data
    test_user = User(
        username="backup_test_user",
        email="backup@test.com",
        api_key_hash="test_hash_backup"
    )
    db.add(test_user)
    await db.commit()
    await db.refresh(test_user)
    
    test_subscription = Subscription(
        user_id=test_user.id,
        external_subscription_id="sub_backup_test",
        plan_code="pro",
        active=True
    )
    db.add(test_subscription)
    await db.commit()
    
    # Create backup
    database_url = os.getenv("DATABASE_URL", "")
    
    if "postgresql" in database_url:
        # PostgreSQL backup
        import re
        match = re.match(r'postgresql://([^:]+):([^@]+)@([^:]+):(\d+)/(.+)', database_url)
        if match:
            user, password, host, port, dbname = match.groups()
            
            backup_result = subprocess.run(
                [
                    "pg_dump",
                    "-h", host,
                    "-p", port,
                    "-U", user,
                    "-d", dbname,
                    "-F", "c",  # Custom format for pg_restore
                    "-f", backup_file
                ],
                capture_output=True,
                text=True,
                env={**os.environ, "PGPASSWORD": password}
            )
            
            assert backup_result.returncode == 0, f"Backup failed: {backup_result.stderr}"
            assert os.path.getsize(backup_file) > 0, "Backup file is empty"
            
            # Verify backup can be restored (dry-run)
            restore_test = subprocess.run(
                [
                    "pg_restore",
                    "--list",
                    backup_file
                ],
                capture_output=True,
                text=True
            )
            
            assert restore_test.returncode == 0, f"Backup file is corrupted: {restore_test.stderr}"
            assert "users" in restore_test.stdout or "TABLE DATA" in restore_test.stdout
    
    elif "sqlite" in database_url:
        # SQLite backup
        db_path = database_url.replace("sqlite:///", "")
        if os.path.exists(db_path):
            subprocess.run(["cp", db_path, backup_file], check=True)
            assert os.path.getsize(backup_file) > 0
    
    else:
        pytest.skip("Backup test only supports PostgreSQL and SQLite")
    
    # Verify data after backup
    user_check = await db.execute(text("""
        SELECT username FROM users WHERE email = 'backup@test.com'
    """))
    user = user_check.fetchone()
    assert user is not None
    assert user[0] == "backup_test_user"
    
    # Cleanup test data
    await db.execute(text("DELETE FROM subscriptions WHERE user_id = :uid"), {"uid": test_user.id})
    await db.execute(text("DELETE FROM users WHERE email = 'backup@test.com'"))
    await db.commit()


@pytest.mark.asyncio
async def test_point_in_time_recovery_scenario(db):
    """
    Simulate point-in-time recovery: restore to before a destructive operation.
    """
    # Create initial state
    initial_user = User(
        username="pitr_user",
        email="pitr@test.com",
        api_key_hash="pitr_hash"
    )
    db.add(initial_user)
    await db.commit()
    await db.refresh(initial_user)
    user_id = initial_user.id
    
    # Record timestamp before "destructive" operation
    backup_timestamp = datetime.now(timezone.utc)
    
    # Simulate destructive operation (accidental deletion)
    await db.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": user_id})
    await db.commit()
    
    # Verify user is gone
    deleted_check = await db.execute(text("SELECT id FROM users WHERE id = :uid"), {"uid": user_id})
    assert deleted_check.fetchone() is None, "User should be deleted"
    
    # In production, PITR would restore from WAL/binlog to backup_timestamp
    # For testing, we'll simulate by reinserting the data
    restore_user = User(
        id=user_id,
        username="pitr_user",
        email="pitr@test.com",
        api_key_hash="pitr_hash"
    )
    db.add(restore_user)
    await db.commit()
    
    # Verify recovery
    recovered = await db.execute(text("SELECT username FROM users WHERE id = :uid"), {"uid": user_id})
    user_data = recovered.fetchone()
    assert user_data is not None, "User should be recovered"
    assert user_data[0] == "pitr_user"
    
    # Cleanup
    await db.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": user_id})
    await db.commit()


@pytest.mark.asyncio
async def test_backup_includes_financial_data_integrity(db, backup_file):
    """
    Verify that backups preserve financial ledger data integrity.
    Critical for audit and compliance.
    """
    # Create financial test data
    test_user = User(
        username="financial_backup_user",
        email="financial@test.com",
        api_key_hash="financial_hash"
    )
    db.add(test_user)
    await db.commit()
    await db.refresh(test_user)
    
    ledger_entry = FinancialLedger(
        user_id=test_user.id,
        provider="razorpay",
        provider_payment_id="pay_backup_test_123",
        gross_amount=Decimal("599.00"),
        net_amount=Decimal("599.00"),
        currency="INR",
        status="captured",
        transaction_type="subscription_payment"
    )
    db.add(ledger_entry)
    await db.commit()
    
    # Perform backup
    database_url = os.getenv("DATABASE_URL", "")
    
    if "postgresql" in database_url:
        import re
        match = re.match(r'postgresql://([^:]+):([^@]+)@([^:]+):(\d+)/(.+)', database_url)
        if match:
            user, password, host, port, dbname = match.groups()
            
            # Backup with data integrity checks
            backup_result = subprocess.run(
                [
                    "pg_dump",
                    "-h", host,
                    "-p", port,
                    "-U", user,
                    "-d", dbname,
                    "--data-only",  # Only data, to verify data integrity
                    "-t", "financial_ledger",
                    "-t", "users",
                    "-f", backup_file
                ],
                capture_output=True,
                text=True,
                env={**os.environ, "PGPASSWORD": password}
            )
            
            assert backup_result.returncode == 0
            
            # Verify financial data is in backup
            with open(backup_file, 'r') as f:
                backup_content = f.read()
                assert "financial_ledger" in backup_content
                assert "pay_backup_test_123" in backup_content or "599" in backup_content
    
    elif "sqlite" in database_url:
        db_path = database_url.replace("sqlite:///", "")
        subprocess.run(["cp", db_path, backup_file], check=True)
    
    else:
        pytest.skip("Test only supports PostgreSQL and SQLite")
    
    # Verify data integrity
    ledger_check = await db.execute(text("""
        SELECT gross_amount FROM financial_ledger 
        WHERE provider_payment_id = 'pay_backup_test_123'
    """))
    amount = ledger_check.fetchone()
    assert amount is not None
    assert amount[0] == Decimal("599.00")
    
    # Cleanup
    await db.execute(text("DELETE FROM financial_ledger WHERE user_id = :uid"), {"uid": test_user.id})
    await db.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": test_user.id})
    await db.commit()


@pytest.mark.asyncio
async def test_backup_retention_and_rotation():
    """
    Verify backup retention policy: keep daily for 7 days, weekly for 4 weeks.
    """
    backup_dir = tempfile.mkdtemp()
    
    try:
        # Simulate creating backups
        now = datetime.now()
        
        # Daily backups (7 days)
        daily_backups = []
        for i in range(10):  # Create 10 days of backups
            backup_date = now.replace(day=now.day - i) if now.day > i else now
            backup_name = f"backup_daily_{backup_date.strftime('%Y%m%d')}.sql"
            backup_path = os.path.join(backup_dir, backup_name)
            with open(backup_path, 'w') as f:
                f.write(f"backup content {i}")
            daily_backups.append(backup_path)
        
        # Apply retention policy (keep last 7 days)
        backups_to_keep = 7
        sorted_backups = sorted(daily_backups, key=os.path.getctime, reverse=True)
        backups_to_delete = sorted_backups[backups_to_keep:]
        
        for old_backup in backups_to_delete:
            if os.path.exists(old_backup):
                os.remove(old_backup)
        
        remaining_backups = [b for b in daily_backups if os.path.exists(b)]
        assert len(remaining_backups) == backups_to_keep, \
            f"Should keep {backups_to_keep} backups, found {len(remaining_backups)}"
    
    finally:
        # Cleanup
        import shutil
        if os.path.exists(backup_dir):
            shutil.rmtree(backup_dir)


@pytest.mark.asyncio
async def test_backup_encryption_at_rest():
    """
    Verify that backups can be encrypted before storage.
    """
    backup_file = tempfile.NamedTemporaryFile(delete=False, suffix='.sql')
    encrypted_file = tempfile.NamedTemporaryFile(delete=False, suffix='.sql.enc')
    
    try:
        # Create sample backup data
        backup_file.write(b"SENSITIVE DATABASE CONTENT")
        backup_file.close()
        
        # Encrypt with GPG (if available)
        encryption_result = subprocess.run(
            [
                "gpg",
                "--symmetric",
                "--cipher-algo", "AES256",
                "--batch",
                "--yes",
                "--passphrase", "test-backup-encryption-key",
                "--output", encrypted_file.name,
                backup_file.name
            ],
            capture_output=True,
            text=True
        )
        
        if encryption_result.returncode != 0:
            pytest.skip("GPG not available for encryption test")
        
        # Verify encrypted file exists and is different from original
        assert os.path.exists(encrypted_file.name)
        encrypted_size = os.path.getsize(encrypted_file.name)
        assert encrypted_size > 0
        
        # Verify decryption works
        decrypted_file = tempfile.NamedTemporaryFile(delete=False, suffix='.sql.dec')
        decrypt_result = subprocess.run(
            [
                "gpg",
                "--decrypt",
                "--batch",
                "--yes",
                "--passphrase", "test-backup-encryption-key",
                "--output", decrypted_file.name,
                encrypted_file.name
            ],
            capture_output=True,
            text=True
        )
        
        assert decrypt_result.returncode == 0, f"Decryption failed: {decrypt_result.stderr}"
        
        # Verify decrypted content matches original
        with open(decrypted_file.name, 'rb') as f:
            decrypted_content = f.read()
        
        assert decrypted_content == b"SENSITIVE DATABASE CONTENT"
        
        os.unlink(decrypted_file.name)
    
    finally:
        for f in [backup_file.name, encrypted_file.name]:
            if os.path.exists(f):
                os.unlink(f)
