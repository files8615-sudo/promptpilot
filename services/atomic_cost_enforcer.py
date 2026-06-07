"""
Atomic Cost Enforcement -- v2.0

Part 1: Replaces SUM(cost_ledger) with a single-row counter per (org_id, period).
Uses SELECT FOR UPDATE to prevent concurrent over-spend.

Flow
────
    BEGIN TRANSACTION
      SELECT usage FOR UPDATE WHERE org_id=X AND period='2026-05'
      IF usage + estimated_cost > budget_limit:
          ROLLBACK -> HTTP 402
      ELSE:
          UPDATE usage SET amount = amount + actual_cost
          INSERT INTO cost_ledger (audit trail)
          COMMIT

Guarantees
──────────
  - Zero concurrent over-spend: row-level lock ensures serialization.
  - Single-row counter: O(1) read vs O(N) SUM scan.
  - Fail-closed: if DB unreachable, reject immediately.
  - Causal ordering: every update carries a monotonic version_id.

Usage
─────
    from services.atomic_cost_enforcer import get_atomic_enforcer

    enforcer = get_atomic_enforcer()
    result = await enforcer.check_and_debit(
        org_id="org_123",
        estimated_cost_usd=0.05,
        budget_limit_usd=50.00,
        request_id="req_abc",
    )
    if not result.allowed:
        return HTTPResponse(402, result.reason)
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

logger = logging.getLogger(__name__)

# ── Configuration ──────────────────────────────────────────────
ENFORCEMENT_TIMEOUT_SEC = float(os.getenv("COST_ENFORCEMENT_TIMEOUT_SEC", "5.0"))
COUNTER_TABLE = "budget_counters"


@dataclass
class EnforcementResult:
    """Result of an atomic cost enforcement check."""
    allowed: bool
    current_usage_usd: float
    budget_limit_usd: float
    projected_usd: float
    reason: str
    version_id: int
    checked_at: float
    trace_id: str = ""


@dataclass
class CausalCostEvent:
    """Every cost mutation carries causal metadata."""
    org_id: str
    period: str
    amount_usd: float
    request_id: str
    version_id: int           # monotonically increasing per (org_id, period)
    source: str               # "api" | "reconciliation" | "correction"
    timestamp: float
    trace_id: str


class AtomicCostEnforcer:
    """
    Row-level locked cost enforcement.

    Each (org_id, period) maps to a single row in budget_counters.
    SELECT FOR UPDATE serializes concurrent checks.
    """

    def __init__(self):
        self._total_checks: int = 0
        self._total_blocks: int = 0
        self._total_debits: int = 0

    async def check_and_debit(
        self,
        org_id: str,
        estimated_cost_usd: float,
        budget_limit_usd: float,
        request_id: str,
        trace_id: str = "",
    ) -> EnforcementResult:
        """
        Atomic check-and-debit in a single DB transaction.

        1. SELECT ... FOR UPDATE (row lock)
        2. Check projected usage
        3. UPDATE counter + INSERT ledger entry (or ROLLBACK)
        """
        self._total_checks += 1
        period = datetime.utcnow().strftime("%Y-%m")

        try:
            result = await asyncio.wait_for(
                self._execute_atomic_debit(
                    org_id=org_id,
                    period=period,
                    estimated_cost_usd=estimated_cost_usd,
                    budget_limit_usd=budget_limit_usd,
                    request_id=request_id,
                    trace_id=trace_id,
                ),
                timeout=ENFORCEMENT_TIMEOUT_SEC,
            )
            if not result.allowed:
                self._total_blocks += 1
            else:
                self._total_debits += 1
            return result

        except asyncio.TimeoutError:
            self._total_blocks += 1
            logger.error(
                "AtomicCostEnforcer: timeout after %.1fs org=%s, fail-closed",
                ENFORCEMENT_TIMEOUT_SEC, org_id,
            )
            return EnforcementResult(
                allowed=False,
                current_usage_usd=0.0,
                budget_limit_usd=budget_limit_usd,
                projected_usd=0.0,
                reason="enforcement_timeout_fail_closed",
                version_id=0,
                checked_at=time.time(),
                trace_id=trace_id,
            )
        except Exception as exc:
            self._total_blocks += 1
            logger.error(
                "AtomicCostEnforcer: DB error org=%s: %s, fail-closed",
                org_id, exc,
            )
            return EnforcementResult(
                allowed=False,
                current_usage_usd=0.0,
                budget_limit_usd=budget_limit_usd,
                projected_usd=0.0,
                reason=f"db_error_fail_closed: {type(exc).__name__}",
                version_id=0,
                checked_at=time.time(),
                trace_id=trace_id,
            )

    async def get_usage(self, org_id: str, period: Optional[str] = None) -> float:
        """Read current usage without locking (for dashboards)."""
        period = period or datetime.utcnow().strftime("%Y-%m")
        from database.models import AsyncReadSessionLocal
        from sqlalchemy import text

        async with AsyncReadSessionLocal() as session:
            result = await session.execute(
                text(f"""
                    SELECT COALESCE(usage_usd, 0.0) 
                    FROM {COUNTER_TABLE} 
                    WHERE org_id = :org_id AND period = :period
                """),
                {"org_id": org_id, "period": period},
            )
            row = result.scalar()
            return float(row) if row else 0.0

    def stats(self) -> dict:
        return {
            "total_checks": self._total_checks,
            "total_blocks": self._total_blocks,
            "total_debits": self._total_debits,
            "block_rate": (
                round(self._total_blocks / max(self._total_checks, 1) * 100, 2)
            ),
        }

    # ── Core atomic operation ──────────────────────────────────

    async def _execute_atomic_debit(
        self,
        org_id: str,
        period: str,
        estimated_cost_usd: float,
        budget_limit_usd: float,
        request_id: str,
        trace_id: str,
    ) -> EnforcementResult:
        """
        Single-transaction atomic check-and-debit.

        Uses raw SQL for SELECT FOR UPDATE which is not natively
        supported by the async ORM in a clean way.
        """
        from database.models import AsyncSessionLocal
        from sqlalchemy import text

        async with AsyncSessionLocal() as session:
            async with session.begin():
                # 1. UPSERT counter row if not exists (INSERT ... ON CONFLICT DO NOTHING)
                await session.execute(
                    text(f"""
                        INSERT INTO {COUNTER_TABLE} (org_id, period, usage_usd, version_id, updated_at)
                        VALUES (:org_id, :period, 0.0, 0, NOW())
                        ON CONFLICT (org_id, period) DO NOTHING
                    """),
                    {"org_id": org_id, "period": period},
                )

                # 2. SELECT FOR UPDATE -- row-level lock
                result = await session.execute(
                    text(f"""
                        SELECT usage_usd, version_id
                        FROM {COUNTER_TABLE}
                        WHERE org_id = :org_id AND period = :period
                        FOR UPDATE
                    """),
                    {"org_id": org_id, "period": period},
                )
                row = result.first()

                if row is None:
                    # Should never happen after UPSERT, but fail-closed
                    return EnforcementResult(
                        allowed=False,
                        current_usage_usd=0.0,
                        budget_limit_usd=budget_limit_usd,
                        projected_usd=0.0,
                        reason="counter_row_missing",
                        version_id=0,
                        checked_at=time.time(),
                        trace_id=trace_id,
                    )

                current_usage = float(row[0])
                current_version = int(row[1])
                projected = current_usage + estimated_cost_usd

                # 3. Budget check
                if projected > budget_limit_usd:
                    # ROLLBACK (implicit -- no commit)
                    # Note: we don't raise, we just return the result.
                    # The session.begin() context manager will rollback
                    # because we haven't committed yet, but since we're
                    # inside async with session.begin(), we need to
                    # explicitly roll back to avoid the implicit commit.
                    await session.rollback()
                    return EnforcementResult(
                        allowed=False,
                        current_usage_usd=current_usage,
                        budget_limit_usd=budget_limit_usd,
                        projected_usd=projected,
                        reason="budget_exceeded",
                        version_id=current_version,
                        checked_at=time.time(),
                        trace_id=trace_id,
                    )

                # 4. UPDATE counter atomically
                new_version = current_version + 1
                await session.execute(
                    text(f"""
                        UPDATE {COUNTER_TABLE}
                        SET usage_usd = usage_usd + :cost,
                            version_id = :new_version,
                            updated_at = NOW()
                        WHERE org_id = :org_id AND period = :period
                    """),
                    {
                        "cost": estimated_cost_usd,
                        "new_version": new_version,
                        "org_id": org_id,
                        "period": period,
                    },
                )

                # 5. INSERT ledger entry (audit trail, same transaction)
                await session.execute(
                    text("""
                        INSERT INTO cost_ledger 
                        (request_id, trace_id, org_id, total_cost_usd, 
                         workflow_profile, task_status, model_cost_usd,
                         retry_cost_usd, evaluation_cost_usd, cache_miss_impact_usd,
                         retry_count, fallback_used, cache_hit, created_at)
                        VALUES (:request_id, :trace_id, :org_id, :cost,
                                'general', 'success', :cost,
                                0.0, 0.0, 0.0,
                                0, false, false, NOW())
                    """),
                    {
                        "request_id": request_id,
                        "trace_id": trace_id,
                        "org_id": org_id,
                        "cost": estimated_cost_usd,
                    },
                )

                # COMMIT is implicit via session.begin() context manager

                return EnforcementResult(
                    allowed=True,
                    current_usage_usd=current_usage + estimated_cost_usd,
                    budget_limit_usd=budget_limit_usd,
                    projected_usd=projected,
                    reason="within_budget",
                    version_id=new_version,
                    checked_at=time.time(),
                    trace_id=trace_id,
                )


# ── Redis Mirror (non-authoritative, for dashboards) ──────────

    async def mirror_to_redis(self, org_id: str, usage_usd: float, version_id: int) -> None:
        """
        Best-effort mirror of the counter to Redis for real-time dashboards.
        Uses version gating: only overwrites if version_id is newer.
        """
        try:
            from services.redis_client_wrapper import get_redis_wrapper
            wrapper = get_redis_wrapper()
            if not wrapper.health.is_available:
                return
            r = wrapper.get_raw_client()
            if not r:
                return

            period = datetime.utcnow().strftime("%Y-%m")
            key = f"budget:counter:{org_id}:{period}"
            version_key = f"budget:version:{org_id}:{period}"

            # Atomic compare-and-set via Lua script
            lua_script = """
            local current_version = tonumber(redis.call('GET', KEYS[2]) or '0')
            local new_version = tonumber(ARGV[2])
            if new_version > current_version then
                redis.call('SET', KEYS[1], ARGV[1], 'EX', 86400 * 35)
                redis.call('SET', KEYS[2], ARGV[2], 'EX', 86400 * 35)
                return 1
            end
            return 0
            """
            await asyncio.wait_for(
                r.eval(lua_script, 2, key, version_key, str(usage_usd), str(version_id)),
                timeout=0.5,
            )
        except Exception as exc:
            logger.debug("AtomicCostEnforcer: Redis mirror failed: %s", exc)


# ── Singleton ──────────────────────────────────────────────────

_enforcer: Optional[AtomicCostEnforcer] = None


def get_atomic_enforcer() -> AtomicCostEnforcer:
    global _enforcer
    if _enforcer is None:
        _enforcer = AtomicCostEnforcer()
    return _enforcer
