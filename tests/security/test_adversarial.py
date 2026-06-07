import pytest
import asyncio
from unittest.mock import AsyncMock

from services.security.remediations import (
    WalletConcurrencyGuard,
    IdempotencyAndSignatureGuard
)

@pytest.mark.asyncio
async def test_wallet_double_spend_prevention():
    """
    Simulates a race condition where 100 concurrent requests attempt to spend
    the remaining balance simultaneously. The DB mock enforces the atomic constraint.
    """
    class MockAtomicDB:
        def __init__(self, initial_balance=10.0):
            self.balance = initial_balance
            self.lock = asyncio.Lock()
            
        def acquire(self):
            return self

        async def __aenter__(self):
            return self
            
        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass

        async def fetchval(self, query, cost, tenant_id):
            async with self.lock:
                if self.balance >= cost:
                    self.balance -= cost
                    # Simulate slight DB latency
                    await asyncio.sleep(0.01)
                    return self.balance
                return None

    db = MockAtomicDB(initial_balance=100.0)
    guard = WalletConcurrencyGuard(db_pool=db)
    
    cost_per_req = 5.0
    num_requests = 100 # Attempting to spend 500 total, but wallet only has 100
    
    results = await asyncio.gather(
        *[guard.atomic_wallet_reserve("tenant_A", cost_per_req) for _ in range(num_requests)],
        return_exceptions=True
    )
    
    successes = [r for r in results if r is True]
    failures = [r for r in results if isinstance(r, Exception)]
    
    # Assert exactly 20 successes (100 / 5) and 80 Insufficient Funds failures
    assert len(successes) == 20
    assert len(failures) == 80
    assert db.balance == 0.0

@pytest.mark.asyncio
async def test_idempotency_setnx_collision():
    """
    Tests that a rapid double replay of a webhook is caught by the SETNX lock.
    """
    class MockRedis:
        def __init__(self):
            self.store = {}
            
        def setnx(self, key, val):
            if key in self.store:
                return 0
            self.store[key] = val
            return 1
            
        def expire(self, key, sec):
            pass

    redis = MockRedis()
    guard = IdempotencyAndSignatureGuard(redis_client=redis)
    
    # First request should succeed
    res1 = await guard.enforce_idempotency_setnx("event_req_1", "org_1")
    assert res1 is True
    
    # Immediate replay should raise 409
    with pytest.raises(Exception) as exc_info:
        await guard.enforce_idempotency_setnx("event_req_1", "org_1")
    assert exc_info.value.status_code == 409

@pytest.mark.asyncio
async def test_hmac_timing_attack_resistance():
    """
    Tests that verify_signature_safe correctly rejects invalid signatures 
    and is resistant to timing attacks (though timing itself is hard to assert in CI).
    """
    guard = IdempotencyAndSignatureGuard(redis_client=None)
    payload = b"{\"event\": \"payment.captured\"}"
    secret = "whsec_test_secret"
    
    # Valid
    import hmac, hashlib
    valid_sig = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
    assert await guard.verify_signature_safe(payload, valid_sig, secret) is True
    
    # Invalid
    with pytest.raises(Exception) as exc_info:
        await guard.verify_signature_safe(payload, "invalid_sig123", secret)
    assert exc_info.value.status_code == 400
