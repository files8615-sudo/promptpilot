import logging
from contextlib import asynccontextmanager
from typing import AsyncGenerator, Optional
from redis.asyncio import Redis

logger = logging.getLogger(__name__)


class IsolationError(Exception):
    """Base class for tenant isolation errors."""
    pass


class ConcurrencyLimitExceededError(IsolationError):
    """Raised when a tenant exceeds their concurrency budget."""
    pass


class QueueQuotaExceededError(IsolationError):
    """Raised when a tenant exceeds their background queue quota."""
    pass


class CircuitBreakerOpenError(IsolationError):
    """Raised when the circuit breaker for a tenant is OPEN."""
    pass


class CircuitBreakerConfig:
    """Configuration for per-tenant circuit breaker."""
    def __init__(self, failure_threshold: int = 5, recovery_timeout: int = 30):
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout


class IsolationGuardV2:
    """
    Tenant Isolation Hardening to prevent noisy neighbor problems and ensure system stability.
    Implements concurrency budgets, queue quotas, and per-tenant circuit breakers.
    """
    
    def __init__(
        self,
        redis_client: Redis,
        max_concurrency_per_tenant: int = 50,
        max_queue_size_per_tenant: int = 100,
        circuit_breaker_config: Optional[CircuitBreakerConfig] = None
    ):
        self.redis = redis_client
        self.max_concurrency = max_concurrency_per_tenant
        self.max_queue_size = max_queue_size_per_tenant
        self.cb_config = circuit_breaker_config or CircuitBreakerConfig()
        
        self.prefix_concurrency = "isolation:concurrency:"
        self.prefix_queue = "isolation:queue:"
        self.prefix_cb_failures = "isolation:cb:failures:"
        self.prefix_cb_open = "isolation:cb:open:"

    async def _check_circuit_breaker(self, tenant_id: str) -> None:
        """Check if the circuit breaker for this tenant is open."""
        try:
            is_open = await self.redis.get(f"{self.prefix_cb_open}{tenant_id}")
            if is_open:
                logger.warning(f"[IsolationGuard] Circuit breaker is OPEN for tenant {tenant_id}. Rejecting request.")
                raise CircuitBreakerOpenError(f"Circuit breaker open for tenant {tenant_id}")
        except CircuitBreakerOpenError:
            raise
        except Exception as e:
            # If Redis fails, we log it but do not block traffic (fail open)
            logger.error(f"[IsolationGuard] Failed to check circuit breaker for tenant {tenant_id}: {e}", exc_info=True)

    async def _record_success(self, tenant_id: str) -> None:
        """Record a successful request to reset circuit breaker failures."""
        try:
            failures_key = f"{self.prefix_cb_failures}{tenant_id}"
            await self.redis.delete(failures_key)
        except Exception as e:
            logger.error(f"[IsolationGuard] Error resetting circuit breaker for tenant {tenant_id}: {e}", exc_info=True)

    async def _record_failure(self, tenant_id: str) -> None:
        """Record a failure for the circuit breaker."""
        try:
            failures_key = f"{self.prefix_cb_failures}{tenant_id}"
            failures = await self.redis.incr(failures_key)
            
            # Set expiry on the failure counter so it represents a rolling window roughly
            if failures == 1:
                await self.redis.expire(failures_key, self.cb_config.recovery_timeout)
            
            if failures >= self.cb_config.failure_threshold:
                open_key = f"{self.prefix_cb_open}{tenant_id}"
                await self.redis.setex(open_key, self.cb_config.recovery_timeout, "1")
                logger.error(f"[IsolationGuard] Circuit breaker TRIPPED for tenant {tenant_id} after {failures} failures.")
        except Exception as e:
            logger.error(f"[IsolationGuard] Error recording failure for tenant {tenant_id}: {e}", exc_info=True)

    @asynccontextmanager
    async def acquire_concurrency(self, tenant_id: str) -> AsyncGenerator[None, None]:
        """
        Context manager to acquire a concurrency slot for a tenant.
        Prevents a single tenant from exhausting worker threads or async limits.
        """
        await self._check_circuit_breaker(tenant_id)

        concurrency_key = f"{self.prefix_concurrency}{tenant_id}"
        
        try:
            current_concurrency = await self.redis.incr(concurrency_key)
            
            # Ensure the key expires eventually in case of a crash or orphaned counters
            if current_concurrency == 1:
                await self.redis.expire(concurrency_key, 60)
            
            if current_concurrency > self.max_concurrency:
                await self.redis.decr(concurrency_key)
                logger.warning(f"[IsolationGuard] Concurrency budget exceeded for tenant {tenant_id} "
                               f"({current_concurrency} > {self.max_concurrency})")
                raise ConcurrencyLimitExceededError(f"Concurrency limit exceeded for tenant {tenant_id}")
            
            yield
            
            # If execution succeeded without unhandled exceptions, record success for CB
            await self._record_success(tenant_id)
            
        except CircuitBreakerOpenError:
            raise
        except ConcurrencyLimitExceededError:
            raise
        except Exception as e:
            # Any other unhandled exception inside the context is considered a backend failure
            logger.error(f"[IsolationGuard] Execution failed for tenant {tenant_id}, recording failure: {e}")
            await self._record_failure(tenant_id)
            raise
        finally:
            try:
                # Always attempt to decrement the concurrency counter
                new_val = await self.redis.decr(concurrency_key)
                if new_val is not None and int(new_val) < 0:
                    await self.redis.set(concurrency_key, "0")
            except Exception as decr_err:
                logger.error(f"[IsolationGuard] Failed to decrement concurrency for tenant {tenant_id}: {decr_err}", exc_info=True)

    @asynccontextmanager
    async def acquire_queue_quota(self, tenant_id: str) -> AsyncGenerator[None, None]:
        """
        Context manager to acquire a queue quota slot before enqueuing background tasks.
        Prevents a noisy neighbor from flooding the background worker queues.
        """
        queue_key = f"{self.prefix_queue}{tenant_id}"
        
        try:
            current_queue = await self.redis.incr(queue_key)
            
            # Set a long TTL to clean up in case background workers fail to decrement
            if current_queue == 1:
                await self.redis.expire(queue_key, 3600)

            if current_queue > self.max_queue_size:
                await self.redis.decr(queue_key)
                logger.warning(f"[IsolationGuard] Queue quota exceeded for tenant {tenant_id} "
                               f"({current_queue} > {self.max_queue_size})")
                raise QueueQuotaExceededError(f"Queue quota exceeded for tenant {tenant_id}")
            
            yield
            
        except QueueQuotaExceededError:
            raise
        except Exception as e:
            logger.error(f"[IsolationGuard] Failed during queue quota acquisition for tenant {tenant_id}: {e}", exc_info=True)
            # If the block raised an exception, it usually means enqueueing failed, so we should release the slot.
            try:
                await self.redis.decr(queue_key)
            except Exception as decr_err:
                logger.error(f"[IsolationGuard] Failed to rollback queue quota for tenant {tenant_id}: {decr_err}")
            raise

    async def release_queue_quota(self, tenant_id: str) -> None:
        """
        Called by background workers once a task completes, to free up the queue quota.
        """
        queue_key = f"{self.prefix_queue}{tenant_id}"
        try:
            new_val = await self.redis.decr(queue_key)
            if new_val is not None and int(new_val) < 0:
                await self.redis.set(queue_key, "0")
        except Exception as e:
            logger.error(f"[IsolationGuard] Failed to release queue quota for tenant {tenant_id}: {e}", exc_info=True)
