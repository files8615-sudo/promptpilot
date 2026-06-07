import hmac
import hashlib
import json
import logging
from typing import Any, Dict
from fastapi import Request, HTTPException

logger = logging.getLogger("security.remediation")

class IdempotencyAndSignatureGuard:
    """
    Remediation for Webhook Replay, Timing Attacks, and Distributed Race Conditions.
    """
    def __init__(self, redis_client):
        self.redis = redis_client

    async def verify_signature_safe(self, payload: bytes, signature_header: str, secret: str) -> bool:
        """
        Prevents HMAC timing attacks using hmac.compare_digest instead of string equality.
        """
        expected_signature = hmac.new(
            secret.encode('utf-8'),
            payload,
            hashlib.sha256
        ).hexdigest()
        
        if not hmac.compare_digest(expected_signature, signature_header):
            logger.warning("Webhook signature mismatch or timing attack detected.")
            raise HTTPException(status_code=400, detail="Invalid signature")
        return True

    async def enforce_idempotency_setnx(self, idempotency_key: str, tenant_id: str, expire_sec: int = 86400) -> bool:
        """
        Prevents rapid double-replays and idempotency collisions across tenants.
        Uses Redis SETNX as a distributed atomic lock.
        """
        # Bind key to tenant to prevent cross-tenant collision attacks
        scoped_key = f"idempotency:{tenant_id}:{idempotency_key}"
        
        # SETNX returns 1 if key was set, 0 if it already existed
        is_first_execution = self.redis.setnx(scoped_key, "locked")
        if not is_first_execution:
            logger.warning(f"Idempotency collision or replay attack blocked for {scoped_key}")
            raise HTTPException(status_code=409, detail="Duplicate request detected")
            
        # Ensure lock expires to prevent permanent deadlocks
        self.redis.expire(scoped_key, expire_sec)
        return True

class WalletConcurrencyGuard:
    """
    Remediation for Wallet Double-Spend via Concurrency Storms.
    """
    def __init__(self, db_pool):
        self.db = db_pool

    async def atomic_wallet_reserve(self, tenant_id: str, cost: float) -> bool:
        """
        Strictly atomic reservation utilizing Postgres row-level locking and constraints.
        Does NOT rely on application-level read-then-write logic.
        """
        query = """
            UPDATE energy_ledger 
            SET balance = balance - $1, 
                version = version + 1
            WHERE tenant_id = $2 
              AND balance >= $1
            RETURNING balance;
        """
        # Execute query. If it returns None, the balance was insufficient (or tenant doesn't exist).
        # The database guarantees atomicity under high concurrent load.
        async with self.db.acquire() as conn:
            result = await conn.fetchval(query, cost, tenant_id)
            if result is None:
                logger.error(f"Concurrency exploit or insufficient funds for {tenant_id}")
                raise HTTPException(status_code=402, detail="Insufficient funds")
            return True

class SemanticCacheGuard:
    """
    Remediation for Semantic Cache Poisoning.
    """
    @staticmethod
    def isolate_cache_key(semantic_hash: str, tenant_id: str, security_level: str) -> str:
        """
        Ensures cross-tenant cache hits are disabled for sensitive data.
        """
        if security_level == "isolated":
            return f"cache:semantic:{tenant_id}:{semantic_hash}"
        return f"cache:semantic:global:{semantic_hash}"
        
class MetricsCardinalityGuard:
    """
    Remediation for Prometheus Cardinality Explosion (DoS).
    """
    @staticmethod
    def sanitize_path_for_metrics(request: Request) -> str:
        """
        Extracts the matched route template instead of the raw URL path.
        Raw: /v1/inference/user123_prompt456 -> Metric: /v1/inference/{prompt_id}
        """
        route = request.scope.get("route")
        if route:
            return route.path
        return "unmatched_route"
