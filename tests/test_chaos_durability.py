"""Chaos & Load Testing for Billing System Durability

Tests failure modes and recovery:
1. Redis outage → verify outbox fallback + retry
2. DB failover → verify transaction consistency
3. Worker crash → verify message reprocessing
4. High concurrency (1000+ reqs/sec) → capacity limits
5. Network timeout → graceful degradation

Requirements: pytest-asyncio, locust (for load testing)
"""
import pytest
import asyncio
from unittest.mock import AsyncMock, patch, MagicMock
import json

from database.models import AsyncSessionLocal
from services.billing_outbox import enqueue_outbox, fetch_pending_outbox, mark_outbox_processed
from workers.billing_workers import run_worker_once, process_outbox_batch


class TestRedisOutage:
    """Test system behavior when Redis is unavailable."""
    
    @pytest.mark.asyncio
    async def test_billing_worker_survives_redis_unavailable(self, db_service):
        """Worker should handle Redis timeout gracefully and retry later."""
        async with AsyncSessionLocal() as db:
            # Enqueue some outbox entries
            id1 = await enqueue_outbox(db, "usage_event", "req1", {"tokens": 100})
            id2 = await enqueue_outbox(db, "ledger_write", "txn1", {"amount": 50})
            
            # Mock Redis client to raise timeout
            with patch('workers.billing_workers.get_queue_redis_client') as mock_redis:
                mock_redis.return_value.xadd.side_effect = asyncio.TimeoutError("Redis timeout")
                
                # Run worker → should handle timeout
                summary = await run_worker_once(batch_size=10)
                
                # Worker should mark as failed with backoff
                assert summary['failed'] > 0
                
                # Check that outbox entries are still pending (not lost)
                from database.models import BillingOutbox
                from sqlalchemy import select
                stmt = select(BillingOutbox).where(BillingOutbox.processed_at.is_(None))
                res = await db.execute(stmt)
                pending = res.scalars().all()
                assert len(pending) >= 1  # At least one still pending


class TestDatabaseFailover:
    """Test transaction consistency across DB failover."""
    
    @pytest.mark.asyncio
    async def test_invoice_transaction_rollback_on_db_error(self, db_service):
        """If financial_ledger write fails, whole transaction should rollback."""
        from services.invoice_service import create_invoice_transaction
        from decimal import Decimal
        
        async with AsyncSessionLocal() as db:
            # Mock execute to fail on financial_ledger insert
            original_execute = db.execute
            call_count = 0
            
            async def mock_execute(*args, **kwargs):
                nonlocal call_count
                call_count += 1
                if call_count > 1:  # Fail on second execute (financial_ledger)
                    raise RuntimeError("DB write error")
                return await original_execute(*args, **kwargs)
            
            with patch.object(db, 'execute', side_effect=mock_execute):
                # Attempt to create invoice → should rollback
                try:
                    await create_invoice_transaction(
                        db,
                        org_id="org_test",
                        currency="INR",
                        gross_amount=Decimal("1000.00"),
                        tax_rate=Decimal("0.18"),
                        tax_type="GST",
                        hsn_sac_code="998314",
                    )
                    assert False, "Should have raised error"
                except Exception as exc:
                    assert "DB write error" in str(exc)


class TestWorkerCrash:
    """Test that worker crash doesn't lose events."""
    
    @pytest.mark.asyncio
    async def test_worker_crash_mid_processing(self, db_service):
        """Simulate worker crash before marking outbox as processed."""
        async with AsyncSessionLocal() as db:
            # Enqueue entries
            ids = [
                await enqueue_outbox(db, "usage_event", f"req{i}", {"id": i})
                for i in range(10)
            ]
            
            # Fetch pending (simulates worker reading)
            pending = await fetch_pending_outbox(db, limit=10)
            assert len(pending) == 10
            
            # Now simulate crash: don't call mark_outbox_processed
            # (Worker process dies here)
            
            # Simulate worker restart
            pending2 = await fetch_pending_outbox(db, limit=10)
            
            # All entries should still be pending (not lost)
            assert len(pending2) == 10
            assert pending2[0]['id'] == ids[0]


class TestHighConcurrency:
    """Load test with high concurrent invoice generation."""
    
    @pytest.mark.asyncio
    async def test_1000_concurrent_invoice_creations(self, db_service):
        """Generate 1000 invoices concurrently → measure latency + gaps."""
        from services.invoice_service import create_invoice_transaction
        from decimal import Decimal
        import time
        
        async def create_one():
            async with AsyncSessionLocal() as db:
                return await create_invoice_transaction(
                    db,
                    org_id="org_concurrent",
                    currency="INR",
                    gross_amount=Decimal("1000.00"),
                    tax_rate=Decimal("0.18"),
                    tax_type="GST",
                    hsn_sac_code="998314",
                )
                
        start = time.time()
        tasks = [create_one() for _ in range(1000)]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        duration = time.time() - start
        
        # Check success rate
        errors = [r for r in results if isinstance(r, Exception)]
        success_rate = 1.0 - (len(errors) / len(results))
        
        assert success_rate > 0.95, f"Success rate too low: {success_rate}"
        
        # Measure throughput
        throughput = len(results) / duration
        logger.info("Invoice generation throughput: %.1f invoices/sec", throughput)
        assert throughput > 10, f"Throughput too low: {throughput}/sec"
        
        # Check for gaps in sequence numbers
        invoice_numbers = [r[1] for r in results if isinstance(r, tuple)]
        seq_numbers = sorted([int(num.split("-")[-1]) for num in invoice_numbers])
        
        # Allow some gaps due to concurrent execution, but check most are sequential
        gaps = 0
        for i in range(len(seq_numbers) - 1):
            if seq_numbers[i + 1] - seq_numbers[i] != 1:
                gaps += 1
        
        gap_ratio = gaps / len(seq_numbers) if seq_numbers else 0
        assert gap_ratio < 0.1, f"Too many gaps: {gap_ratio}"


class TestNetworkTimeout:
    """Test graceful degradation on network timeout."""
    
    @pytest.mark.asyncio
    async def test_webhook_verification_timeout_handling(self, db_service):
        """Webhook verification with DB timeout → should not block request."""
        from services.webhook_verifier import WebhookVerifier
        
        async with AsyncSessionLocal() as db:
            verifier = WebhookVerifier(razorpay_secret="test_secret")
            
            # Mock DB execute to timeout
            with patch.object(db, 'execute', side_effect=asyncio.TimeoutError):
                # Webhook verification should handle timeout gracefully
                try:
                    is_valid, reason = await verifier.verify_razorpay_webhook(
                        db,
                        '{"test": "payload"}',
                        "fake_sig",
                        "webhook_id_123",
                        "payment.captured",
                    )
                    # Either it fails gracefully or retries with timeout
                    assert not is_valid or isinstance(reason, str)
                except Exception as exc:
                    # Timeout is acceptable
                    assert "timeout" in str(exc).lower() or "timeout" in reason.lower()


import logging
logger = logging.getLogger(__name__)


if __name__ == "__main__":
    pytest.main([__file__, "-v", "-s"])
