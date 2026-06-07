"""
Consistency Guard -- Global Truth Layer v1.0

Defines and enforces the Source-of-Truth contract for every domain in the
system.  Every critical read/write must pass through this guard so that:

  - Billing decisions ALWAYS read from PostgreSQL (never Redis).
  - Policy config ALWAYS reads from versioned PostgreSQL (Redis is cache).
  - Cache lookups use Redis (ephemeral, non-authoritative).
  - Routing state uses Redis with safe defaults as fallback.
  - Idempotency uses Redis for hot-path dedup + DB for audit trail.

Architecture
────────────
  ┌─────────────┐      ┌────────────────────┐       ┌──────────┐
  │  Caller      │─────▶│  ConsistencyGuard  │──┬───▶│ Postgres │ (authoritative)
  │ (service)    │      │  (validates path)   │  │    └──────────┘
  └─────────────┘      └────────────────────┘  │    ┌──────────┐
                                                └───▶│  Redis   │ (ephemeral)
                                                     └──────────┘

Usage
─────
    from services.consistency_guard import get_consistency_guard, Domain

    guard = get_consistency_guard()
    guard.assert_authoritative(Domain.BILLING, "postgres")  # ok
    guard.assert_authoritative(Domain.BILLING, "redis")     # raises ConsistencyViolation
"""
from __future__ import annotations

import enum
import logging
import time
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)


# ── Domain definitions ─────────────────────────────────────────

class Domain(str, enum.Enum):
    BILLING = "billing"
    POLICY_CONFIG = "policy_config"
    CACHE = "cache"
    ROUTING_STATE = "routing_state"
    IDEMPOTENCY = "idempotency"
    QUOTA = "quota"


class Store(str, enum.Enum):
    POSTGRES = "postgres"
    REDIS = "redis"
    MEMORY = "memory"


class ConsistencyViolation(RuntimeError):
    """Raised when a read/write targets a non-authoritative store."""
    pass


@dataclass(frozen=True)
class DomainContract:
    """Immutable source-of-truth contract for a single domain."""
    domain: Domain
    authoritative_store: Store
    allowed_read_stores: tuple[Store, ...]
    allowed_write_stores: tuple[Store, ...]
    fallback_behavior: str   # human-readable; what happens when authoritative store is down
    consistency_level: str   # "strong" | "eventual" | "ephemeral"
    notes: str = ""


# ── Contracts (immutable, declared once) ────────────────────────

CONTRACTS: dict[Domain, DomainContract] = {
    Domain.BILLING: DomainContract(
        domain=Domain.BILLING,
        authoritative_store=Store.POSTGRES,
        allowed_read_stores=(Store.POSTGRES,),
        allowed_write_stores=(Store.POSTGRES,),
        fallback_behavior="Reject request with 402 -- never estimate from Redis",
        consistency_level="strong",
        notes="All quota decisions use DB-backed counters; Redis is audit-only",
    ),
    Domain.POLICY_CONFIG: DomainContract(
        domain=Domain.POLICY_CONFIG,
        authoritative_store=Store.POSTGRES,
        allowed_read_stores=(Store.POSTGRES, Store.REDIS),
        allowed_write_stores=(Store.POSTGRES,),
        fallback_behavior="Use in-process defaults if DB unreachable; Redis is read-cache",
        consistency_level="strong",
        notes="Versioned config; Redis is cache with TTL; all writes go to DB first",
    ),
    Domain.CACHE: DomainContract(
        domain=Domain.CACHE,
        authoritative_store=Store.REDIS,
        allowed_read_stores=(Store.REDIS,),
        allowed_write_stores=(Store.REDIS,),
        fallback_behavior="Cache MISS -- proceed without cache; no correctness impact",
        consistency_level="ephemeral",
        notes="Non-authoritative; loss of cache data is acceptable",
    ),
    Domain.ROUTING_STATE: DomainContract(
        domain=Domain.ROUTING_STATE,
        authoritative_store=Store.REDIS,
        allowed_read_stores=(Store.REDIS, Store.MEMORY),
        allowed_write_stores=(Store.REDIS,),
        fallback_behavior="Use safe static defaults; disable adaptive routing",
        consistency_level="eventual",
        notes="Weights are adaptive; Redis is primary; memory holds frozen snapshot",
    ),
    Domain.IDEMPOTENCY: DomainContract(
        domain=Domain.IDEMPOTENCY,
        authoritative_store=Store.REDIS,
        allowed_read_stores=(Store.REDIS,),
        allowed_write_stores=(Store.REDIS, Store.POSTGRES),
        fallback_behavior="Relax dedup; log duplicate risk; never block the pipeline",
        consistency_level="eventual",
        notes="Hot-path dedup in Redis (TTL 24h); DB audit for long-term",
    ),
    Domain.QUOTA: DomainContract(
        domain=Domain.QUOTA,
        authoritative_store=Store.POSTGRES,
        allowed_read_stores=(Store.POSTGRES, Store.REDIS),
        allowed_write_stores=(Store.POSTGRES,),
        fallback_behavior="Fail-closed: reject if DB unreachable",
        consistency_level="strong",
        notes="Redis counter is real-time guard; DB is authoritative ledger; reconciliation syncs them",
    ),
}


# ── Guard Implementation ────────────────────────────────────────

@dataclass
class _ViolationRecord:
    domain: str
    actual_store: str
    operation: str  # "read" | "write"
    timestamp: float
    caller: str


class ConsistencyGuard:
    """
    Runtime enforcement layer for the Global Truth contracts.

    Call assert_authoritative() before any critical read/write to ensure
    the operation targets the correct store for the domain.

    In production, violations raise ConsistencyViolation (fail-fast).
    In audit-only mode, violations are logged but not raised.
    """

    def __init__(self, *, fail_fast: bool = True, max_violations_log: int = 500):
        self._fail_fast = fail_fast
        self._violations: list[_ViolationRecord] = []
        self._max_log = max_violations_log
        self._check_count: int = 0
        self._violation_count: int = 0

    # ── Public API ─────────────────────────────────────────────

    def assert_authoritative_read(
        self,
        domain: Domain,
        actual_store: Store,
        caller: str = "unknown",
    ) -> None:
        """Validate that a READ targets an allowed store for this domain."""
        self._check_count += 1
        contract = CONTRACTS.get(domain)
        if contract is None:
            raise ConsistencyViolation(f"No contract defined for domain={domain}")

        if actual_store not in contract.allowed_read_stores:
            self._record_violation(domain, actual_store, "read", caller)
            if self._fail_fast:
                raise ConsistencyViolation(
                    f"Consistency violation: {domain.value} READ from {actual_store.value} "
                    f"is not allowed. Allowed: {[s.value for s in contract.allowed_read_stores]}. "
                    f"Caller: {caller}"
                )

    def assert_authoritative_write(
        self,
        domain: Domain,
        actual_store: Store,
        caller: str = "unknown",
    ) -> None:
        """Validate that a WRITE targets an allowed store for this domain."""
        self._check_count += 1
        contract = CONTRACTS.get(domain)
        if contract is None:
            raise ConsistencyViolation(f"No contract defined for domain={domain}")

        if actual_store not in contract.allowed_write_stores:
            self._record_violation(domain, actual_store, "write", caller)
            if self._fail_fast:
                raise ConsistencyViolation(
                    f"Consistency violation: {domain.value} WRITE to {actual_store.value} "
                    f"is not allowed. Allowed: {[s.value for s in contract.allowed_write_stores]}. "
                    f"Caller: {caller}"
                )

    def get_contract(self, domain: Domain) -> DomainContract:
        """Return the immutable contract for a domain."""
        c = CONTRACTS.get(domain)
        if c is None:
            raise KeyError(f"No contract for domain={domain}")
        return c

    def get_all_contracts(self) -> dict[str, dict]:
        """Return all contracts as a serializable dict (for dashboard)."""
        result = {}
        for d, c in CONTRACTS.items():
            result[d.value] = {
                "authoritative_store": c.authoritative_store.value,
                "allowed_read_stores": [s.value for s in c.allowed_read_stores],
                "allowed_write_stores": [s.value for s in c.allowed_write_stores],
                "fallback_behavior": c.fallback_behavior,
                "consistency_level": c.consistency_level,
                "notes": c.notes,
            }
        return result

    def stats(self) -> dict:
        """Return runtime stats for observability."""
        return {
            "total_checks": self._check_count,
            "total_violations": self._violation_count,
            "fail_fast": self._fail_fast,
            "recent_violations": [
                {
                    "domain": v.domain,
                    "store": v.actual_store,
                    "operation": v.operation,
                    "caller": v.caller,
                    "ts": v.timestamp,
                }
                for v in self._violations[-10:]
            ],
        }

    # ── Private ────────────────────────────────────────────────

    def _record_violation(
        self, domain: Domain, actual_store: Store, operation: str, caller: str
    ) -> None:
        self._violation_count += 1
        rec = _ViolationRecord(
            domain=domain.value,
            actual_store=actual_store.value,
            operation=operation,
            timestamp=time.time(),
            caller=caller,
        )
        self._violations.append(rec)
        if len(self._violations) > self._max_log:
            self._violations = self._violations[-self._max_log:]

        logger.error(
            "CONSISTENCY VIOLATION: domain=%s store=%s op=%s caller=%s",
            domain.value, actual_store.value, operation, caller,
        )


# ── Singleton ──────────────────────────────────────────────────

_guard: Optional[ConsistencyGuard] = None


def get_consistency_guard() -> ConsistencyGuard:
    global _guard
    if _guard is None:
        _guard = ConsistencyGuard(fail_fast=True)
    return _guard
