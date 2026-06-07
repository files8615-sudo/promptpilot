import asyncio
import logging
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from database.models import AsyncSessionLocal
import shared_state
from prometheus_client import Counter

logger = logging.getLogger(__name__)

BILLING_INVARIANT_VIOLATIONS = Counter(
    "billing_invariant_violations_total",
    "Total billing invariant violations detected",
)

async def check_billing_invariants():
    """Periodic checker to detect and alert on subscription/budget data corruption."""
    while True:
        try:
            await asyncio.sleep(300)  # every 5 min
            async with AsyncSessionLocal() as db:
                # Check for multiple active subscriptions
                query = text("""
                    SELECT user_id, organization_id, COUNT(*) 
                    FROM subscriptions 
                    WHERE active=TRUE 
                    GROUP BY user_id, organization_id 
                    HAVING COUNT(*) > 1
                """)
                result = await db.execute(query)
                rows = result.fetchall()
                if rows:
                    shared_state.BILLING_DISABLED = True
                    BILLING_INVARIANT_VIOLATIONS.inc()
                    logger.critical("BILLING KILL-SWITCH TRIGGERED: Multiple active subscriptions detected by periodic checker: %s", rows)
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error("Error in check_billing_invariants: %s", e)

BILLING_RECONCILIATION_FAILURES = Counter(
    "billing_reconciliation_failures_total",
    "Total billing reconciliation failures",
)

BILLING_RECONCILIATION_AUTO_CONTAINMENTS = Counter(
    "billing_reconciliation_auto_containments_total",
    "Total tenants isolated by reconciliation auto-containment",
)

BILLING_AUDIT_CHAIN_INTEGRITY_FAILURES = Counter(
    "billing_audit_chain_integrity_failures_total",
    "Total billing audit log chain integrity failures",
)

async def check_daily_drift_reconciliation():
    """Daily reconciliation job to verify financial data integrity with deep row-level checks."""
    import json
    from datetime import datetime, timezone, timedelta
    
    while True:
        try:
            await asyncio.sleep(86400)
            async with AsyncSessionLocal() as db:
                corrupted_requests = []
                report = []

                # Orphan ledger check
                orphan_query = text("""
                    SELECT cl.request_id, cl.subscription_id, cl.user_id
                    FROM cost_ledger cl
                    LEFT JOIN subscriptions s ON cl.subscription_id = s.id
                    WHERE s.id IS NULL AND cl.subscription_id IS NOT NULL
                """)
                orphans = await db.execute(orphan_query)
                for row in orphans.fetchall():
                    corrupted_requests.append({"request_id": row[0], "subscription_id": row[1], "user_id": row[2]})
                    report.append(f"Request {row[0]}: Orphan ledger, missing subscription {row[1]}")

                # Fetch ledgers for deep checks
                query = text("""
                    SELECT request_id, finalized_at, cost_breakdown, created_at, task_status, subscription_id, user_id
                    FROM cost_ledger
                """)
                result = await db.execute(query)
                rows = result.fetchall()
                
                now = datetime.now(timezone.utc).replace(tzinfo=None)
                
                for row in rows:
                    req_id, finalized_at, breakdown_json, created_at, task_status, sub_id, user_id = row
                    
                    if finalized_at is None and task_status == "reserved":
                        # Check missing finalize (if older than 1 hour)
                        if created_at and (now - created_at) > timedelta(hours=1):
                            corrupted_requests.append({"request_id": req_id, "subscription_id": sub_id, "user_id": user_id})
                            report.append(f"Request {req_id}: Missing finalize (stuck in reserved since {created_at})")
                    
                    # If finalized, verify the delta
                    if finalized_at is not None and breakdown_json:
                        if isinstance(breakdown_json, str):
                            breakdown = json.loads(breakdown_json)
                        else:
                            breakdown = breakdown_json
                        
                        prompt = int(breakdown.get("prompt_tokens", 0))
                        output = int(breakdown.get("output_tokens", 0))
                        estimated = int(breakdown.get("estimated_tokens", 1))
                        
                        actual_tokens = prompt + output
                        expected_delta = actual_tokens - estimated
                        
                        # Fetch the actual delta recorded in audit logs
                        audit_query = text("SELECT SUM(delta) FROM billing_audit_logs WHERE request_id = :req_id AND event_type = 'finalize'")
                        audit_res = await db.execute(audit_query, {"req_id": req_id})
                        audit_delta = audit_res.scalar() or 0
                        
                        if audit_delta != expected_delta:
                            # Double delta or mismatch
                            corrupted_requests.append({"request_id": req_id, "subscription_id": sub_id, "user_id": user_id})
                            report.append(f"Request {req_id}: Delta mismatch. Expected {expected_delta}, got {audit_delta} in audit logs")

                # Verify Audit Log Chain Integrity
                audit_logs_query = text("SELECT id, request_id, previous_hash, row_hash, subscription_id, user_id, delta, before_quota, after_quota, event_type FROM billing_audit_logs ORDER BY id ASC")
                audit_logs_res = await db.execute(audit_logs_query)
                audit_logs = audit_logs_res.fetchall()
                
                import hashlib
                expected_prev = "GENESIS"
                for alog in audit_logs:
                    l_id, l_req, l_prev_hash, l_hash, l_sub, l_user, l_delta, l_before, l_after, l_event = alog
                    if l_prev_hash != expected_prev:
                        corrupted_requests.append({"request_id": l_req, "subscription_id": l_sub, "user_id": l_user})
                        report.append(f"Audit {l_id}: Chain broken. Expected prev {expected_prev}, got {l_prev_hash}")
                        BILLING_AUDIT_CHAIN_INTEGRITY_FAILURES.inc()
                        
                    serialized_data = json.dumps({
                        "request_id": l_req,
                        "subscription_id": l_sub,
                        "user_id": l_user,
                        "delta": l_delta,
                        "before_quota": l_before,
                        "after_quota": l_after,
                        "event_type": l_event
                    }, sort_keys=True)
                    computed_hash = hashlib.sha256((l_prev_hash + serialized_data).encode('utf-8')).hexdigest()
                    
                    if computed_hash != l_hash:
                        corrupted_requests.append({"request_id": l_req, "subscription_id": l_sub, "user_id": l_user})
                        report.append(f"Audit {l_id}: Hash mismatch. Expected {computed_hash}, got {l_hash}")
                        BILLING_AUDIT_CHAIN_INTEGRITY_FAILURES.inc()
                        
                    expected_prev = l_hash

                if corrupted_requests:
                    BILLING_RECONCILIATION_FAILURES.inc(len(corrupted_requests))
                    logger.critical("BILLING RECONCILIATION FAILED. Corrupted requests: %s", [c['request_id'] for c in corrupted_requests])
                    for r in report:
                        logger.error(" - %s", r)
                    
                    # Auto-Containment
                    for c in corrupted_requests:
                        target_entity = c['subscription_id'] or c['user_id']
                        if target_entity:
                            shared_state.disable_entity(target_entity)
                            BILLING_RECONCILIATION_AUTO_CONTAINMENTS.inc()
                            
                        # Mark cost ledger as corrupted
                        update_query = text("UPDATE cost_ledger SET task_status='corrupted' WHERE request_id=:req_id")
                        await db.execute(update_query, {"req_id": c['request_id']})
                    
                    await db.commit()
                    
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error("Error in check_daily_drift_reconciliation: %s", e)

_daily_task = None

def start_daily_drift_reconciliation():
    global _daily_task
    if _daily_task is None:
        _daily_task = asyncio.create_task(check_daily_drift_reconciliation())

def stop_daily_drift_reconciliation():
    global _daily_task
    if _daily_task is not None:
        _daily_task.cancel()
        _daily_task = None

_checker_task = None

def start_billing_checker():
    global _checker_task
    if _checker_task is None:
        _checker_task = asyncio.create_task(check_billing_invariants())
    start_daily_drift_reconciliation()

def stop_billing_checker():
    global _checker_task
    if _checker_task is not None:
        _checker_task.cancel()
        _checker_task = None
    stop_daily_drift_reconciliation()
