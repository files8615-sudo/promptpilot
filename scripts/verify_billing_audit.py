import asyncio
import argparse
import json
import hashlib
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from database.models import BillingAuditLog
from database.models import BillingAuditLog, AsyncSessionLocal
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("audit_verifier")

async def verify_audit_chain():
    """Verify the integrity of the billing audit logs."""
    logger.info("Starting billing audit log verification...")
    
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(BillingAuditLog).order_by(BillingAuditLog.id.asc())
        )
        logs = result.scalars().all()
        
    if not logs:
        logger.info("No audit logs found. System is clean.")
        return True

    expected_prev = "GENESIS"
    failures = 0
    
    for log in logs:
        if log.previous_hash != expected_prev:
            logger.error(f"Chain broken at log ID {log.id}. Expected prev {expected_prev}, got {log.previous_hash}")
            failures += 1
            
        serialized_data = json.dumps({
            "request_id": log.request_id,
            "subscription_id": log.subscription_id,
            "user_id": log.user_id,
            "delta": log.delta,
            "before_quota": log.before_quota,
            "after_quota": log.after_quota,
            "event_type": log.event_type
        }, sort_keys=True)
        
        computed_hash = hashlib.sha256((log.previous_hash + serialized_data).encode('utf-8')).hexdigest()
        
        if computed_hash != log.row_hash:
            logger.error(f"Hash mismatch at log ID {log.id}. Expected {computed_hash}, got {log.row_hash}")
            failures += 1
            
        expected_prev = log.row_hash
        
    if failures == 0:
        logger.info(f"Verification successful. {len(logs)} audit logs are cryptographically sound.")
        return True
    else:
        logger.critical(f"Verification FAILED with {failures} integrity violations!")
        return False

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Verify Billing Audit Hash Chain")
    args = parser.parse_args()
    
    success = asyncio.run(verify_audit_chain())
    exit(0 if success else 1)
