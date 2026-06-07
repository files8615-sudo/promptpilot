"""
Sharded Cost Accounting -- v3.0

Part 1: Contention-Free Cost Enforcement

Replaces single-row SELECT FOR UPDATE with adaptive sharded counters:

  Schema: (org_id, time_bucket, shard_id)
    - shard_id = hash(request_id) % N
    - time_bucket = minute-level (YYYY-MM-DD-HH:MM)
    - each shard is an independent counter row

This eliminates hot-row contention entirely:
  - N concurrent requests hit N different rows
  - No lock convoy under load
  - Stable latency at any concurrency level

Read Path (fast, non-locking):
  Redis rolling aggregate cache -> updated by periodic reconciliation.
  Dashboard reads are O(1).

Write Path (sharded, minimal contention):
  Each request writes to exactly ONE shard row.
  SELECT FOR UPDATE still used per-shard for correctness,
  but contention probability = 1/N (vs 1/1 before).

Reconciliation:
  Background loop sums shards per (org_id, period) every RECONCILE_INTERVAL_SEC
  and writes the aggregate to:
    - Redis rolling cache
    - A monthly rollup row in budget_counters (for fast quota checks)

Usage
─────
    from services.sharded_cost_accounting import get_sharded_enforcer

    enforcer = get_sharded_enforcer()
    result = await enforcer.check_and_debit(
        org_id="org_123",
        estimated_cost_usd=0.05,
        budget_limit_usd=50.00,
        request_id="req_abc",
    )
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)

# ── Configuration ──────────────────────────────────────────────
DEFAULT_SHARD_COUNT = int(os.getenv("COST_SHARD_COUNT", "16"))
MAX_SHARD_COUNT = int(os.getenv("COST_MAX_SHARD_COUNT", "64"))
SCALE_UP_THRESHOLD_RPS = float(os.getenv("COST_SCALE_UP_RPS", "200"))
SCALE_DOWN_THRESHOLD_RPS = float(os.getenv("COST_SCALE_DOWN_RPS", "20"))
ENFORCEMENT_TIMEOUT_SEC = float(os.getenv("COST_ENFORCEMENT_TIMEOUT_SEC", "5.0"))
RECONCILE_INTERVAL_SEC = int(os.getenv("COST_RECONCILE_INTERVAL_SEC", "30"))
SHARD_TABLE = "budget_shards"
ROLLUP_TABLE = "budget_counters"


def _shard_id(request_id: str, num_shards: int) -> int:
    """Deterministic shard assignment via hash."""
    h = hashlib.sha256(request_id.encode()).hexdigest()
    return int(h[:8], 16) % num_shards


def _time_bucket() -> str:
    """Minute-level time bucket: YYYY-MM-DD-HH:MM."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d-%H:%M")


def _period() -> str:
    """Monthly period: YYYY-MM."""
    return datetime.now(timezone.utc).strftime("%Y-%m")


@dataclass
class ShardedEnforcementResult:
    """Result of a sharded cost enforcement check."""
    allowed: bool
    current_usage_usd: float       # aggregate from Redis cache (approximate)
    budget_limit_usd: float
    shard_id: int
    time_bucket: str
    reason: str
    checked_at: float
    trace_id: str = ""
    latency_ms: float = 0.0


class ShardedCostEnforcer:
    """
    Contention-free cost enforcement via adaptive sharded counters.

    Write path: hash(request_id) % N -> write to one shard row only.
    Read path: Redis aggregate cache (updated by reconciliation loop).
    Budget check: Redis cache + headroom tolerance (async-safe).
    """

    def __init__(self):
        self._num_shards = DEFAULT_SHARD_COUNT
        self._total_checks: int = 0
        self._total_blocks: int = 0
        self._total_debits: int = 0
        self._total_reconciliations: int = 0
        self._request_timestamps: list[float] = []
        self._reconcile_task: Optional[asyncio.Task] = None
        self._running = False

    # ── Lifecycle ──────────────────────────────────────────────

    def start_reconciliation_loop(self) -> Optional[asyncio.Task]:
        if self._reconcile_task and not self._reconcile_task.done():
            return self._reconcile_task
        self._running = True
        self._reconcile_task = asyncio.create_task(
            self._reconciliation_loop(), name="shard_reconciliation"
        )
        logger.info(
            "ShardedCostEnforcer: reconciliation started (shards=%d, interval=%ds)",
            self._num_shards, RECONCILE_INTERVAL_SEC,
        )
        return self._reconcile_task

    def stop_reconciliation_loop(self) -> None:
        self._running = False
        if self._reconcile_task and not self._reconcile_task.done():
            self._reconcile_task.cancel()
            self._reconcile_task = None
        logger.info("ShardedCostEnforcer: reconciliation stopped")

    # ── Write Path (sharded) ───────────────────────────────────

    async def check_and_debit(
        self,
        org_id: str,
        estimated_cost_usd: float,
        budget_limit_usd: float,
        request_id: str,
        trace_id: str = "",
    ) -> ShardedEnforcementResult:
        """
        1. Read aggregate usage from Redis cache (non-locking, O(1)).
        2. If aggregate + estimate > budget -> reject immediately.
        3. Else -> write to shard row via SELECT FOR UPDATE (minimal contention).
        4. Mirror shard write to Redis via INCRBY.
        """
        self._total_checks += 1
        self._track_rps()
        start = time.monotonic()
        shard = _shard_id(request_id, self._num_shards)
        bucket = _time_bucket()
        period = _period()

        try:
            result = await asyncio.wait_for(
                self._execute_sharded_debit(
                    org_id=org_id,
                    period=period,
                    shard_id=shard,
                    time_bucket=bucket,
                    estimated_cost_usd=estimated_cost_usd,
                    budget_limit_usd=budget_limit_usd,
                    request_id=request_id,
                    trace_id=trace_id,
                ),
                timeout=ENFORCEMENT_TIMEOUT_SEC,
            )
            elapsed_ms = (time.monotonic() - start) * 1000
            result.latency_ms = round(elapsed_ms, 2)

            if not result.allowed:
                self._total_blocks += 1
            else:
                self._total_debits += 1
            return result

        except asyncio.TimeoutError:
            self._total_blocks += 1
            return ShardedEnforcementResult(
                allowed=False,
                current_usage_usd=0.0,
                budget_limit_usd=budget_limit_usd,
                shard_id=shard,
                time_bucket=bucket,
                reason="enforcement_timeout_fail_closed",
                checked_at=time.time(),
                trace_id=trace_id,
                latency_ms=ENFORCEMENT_TIMEOUT_SEC * 1000,
            )
        except Exception as exc:
            self._total_blocks += 1
            logger.error(
                "ShardedCostEnforcer: error org=%s shard=%d: %s, fail-closed",
                org_id, shard, exc,
            )
            return ShardedEnforcementResult(
                allowed=False,
                current_usage_usd=0.0,
                budget_limit_usd=budget_limit_usd,
                shard_id=shard,
                time_bucket=bucket,
                reason=f"db_error_fail_closed: {type(exc).__name__}",
                checked_at=time.time(),
                trace_id=trace_id,
                latency_ms=(time.monotonic() - start) * 1000,
            )

    async def get_usage(self, org_id: str, period: Optional[str] = None) -> float:
        """Read aggregate usage from Redis cache (fast, non-locking)."""
        period = period or _period()
        cache_key = f"budget:aggregate:{org_id}:{period}"
        try:
            from services.redis_client_wrapper import get_redis_wrapper
            wrapper = get_redis_wrapper()
            if wrapper.health.is_available:
                val = await wrapper.execute(
                    lambda r: r.get(cache_key),
                    fallback_value=None,
                    label="shard_usage_read",
                )
                if val is not None:
                    return float(val)
        except Exception:
            pass

        # Fallback: sum from DB
        return await self._sum_shards_from_db(org_id, period)

    # ── Core Sharded Write ─────────────────────────────────────

    async def _execute_sharded_debit(
        self,
        org_id: str,
        period: str,
        shard_id: int,
        time_bucket: str,
        estimated_cost_usd: float,
        budget_limit_usd: float,
        request_id: str,
        trace_id: str,
    ) -> ShardedEnforcementResult:
        """
        Atomic debit against one shard row.
        Budget check uses Redis aggregate (fast) + headroom tolerance.
        """
        # Step 1: Fast budget check from Redis aggregate
        cached_usage = await self.get_usage(org_id, period)
        headroom = budget_limit_usd * 0.02  # 2% tolerance for async drift
        if cached_usage + estimated_cost_usd > budget_limit_usd + headroom:
            return ShardedEnforcementResult(
                allowed=False,
                current_usage_usd=cached_usage,
                budget_limit_usd=budget_limit_usd,
                shard_id=shard_id,
                time_bucket=time_bucket,
                reason="budget_exceeded_cached",
                checked_at=time.time(),
                trace_id=trace_id,
            )

        # Step 2: Atomic shard write (SELECT FOR UPDATE on shard row only)
        from database.models import AsyncSessionLocal
        from sqlalchemy import text

        async with AsyncSessionLocal() as session:
            async with session.begin():
                # UPSERT shard row
                await session.execute(
                    text(f"""
                        INSERT INTO {SHARD_TABLE}
                        (org_id, period, shard_id, time_bucket, usage_usd, write_count, updated_at)
                        VALUES (:org_id, :period, :shard_id, :bucket, 0.0, 0, NOW())
                        ON CONFLICT (org_id, period, shard_id, time_bucket) DO NOTHING
                    """),
                    {"org_id": org_id, "period": period,
                     "shard_id": shard_id, "bucket": time_bucket},
                )

                # Lock THIS shard row only (not the entire org)
                row = (await session.execute(
                    text(f"""
                        SELECT usage_usd FROM {SHARD_TABLE}
                        WHERE org_id = :org_id AND period = :period
                          AND shard_id = :shard_id AND time_bucket = :bucket
                        FOR UPDATE
                    """),
                    {"org_id": org_id, "period": period,
                     "shard_id": shard_id, "bucket": time_bucket},
                )).first()

                if row is None:
                    await session.rollback()
                    return ShardedEnforcementResult(
                        allowed=False,
                        current_usage_usd=cached_usage,
                        budget_limit_usd=budget_limit_usd,
                        shard_id=shard_id,
                        time_bucket=time_bucket,
                        reason="shard_row_missing",
                        checked_at=time.time(),
                        trace_id=trace_id,
                    )

                # Update shard counter
                await session.execute(
                    text(f"""
                        UPDATE {SHARD_TABLE}
                        SET usage_usd = usage_usd + :cost,
                            write_count = write_count + 1,
                            updated_at = NOW()
                        WHERE org_id = :org_id AND period = :period
                          AND shard_id = :shard_id AND time_bucket = :bucket
                    """),
                    {"cost": estimated_cost_usd, "org_id": org_id,
                     "period": period, "shard_id": shard_id, "bucket": time_bucket},
                )

                # Insert ledger entry (audit trail)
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
                    {"request_id": request_id, "trace_id": trace_id,
                     "org_id": org_id, "cost": estimated_cost_usd},
                )

                # COMMIT implicit

        # Step 3: Mirror to Redis aggregate (best-effort INCRBYFLOAT)
        await self._mirror_to_redis(org_id, period, estimated_cost_usd)

        return ShardedEnforcementResult(
            allowed=True,
            current_usage_usd=cached_usage + estimated_cost_usd,
            budget_limit_usd=budget_limit_usd,
            shard_id=shard_id,
            time_bucket=time_bucket,
            reason="within_budget",
            checked_at=time.time(),
            trace_id=trace_id,
        )

    async def _mirror_to_redis(
        self, org_id: str, period: str, amount_usd: float
    ) -> None:
        """Best-effort Redis aggregate update via INCRBYFLOAT."""
        try:
            from services.redis_client_wrapper import get_redis_wrapper
            wrapper = get_redis_wrapper()
            if not wrapper.health.is_available:
                return
            r = wrapper.get_raw_client()
            if not r:
                return
            cache_key = f"budget:aggregate:{org_id}:{period}"
            pipe = r.pipeline()
            pipe.incrbyfloat(cache_key, amount_usd)
            pipe.expire(cache_key, 86400 * 35)  # 35 days
            await asyncio.wait_for(pipe.execute(), timeout=0.3)
        except Exception as exc:
            logger.debug("ShardedCostEnforcer: Redis mirror failed: %s", exc)

    # ── Reconciliation Loop ────────────────────────────────────

    async def _reconciliation_loop(self) -> None:
        """Periodically sum all shards per (org_id, period) -> Redis + rollup row."""
        while self._running:
            try:
                await self._reconcile_all()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("ShardedCostEnforcer: reconciliation error (non-critical): %s", exc)
            await asyncio.sleep(RECONCILE_INTERVAL_SEC)

    async def _reconcile_all(self) -> None:
        """Sum shards and update Redis aggregate + monthly rollup."""
        from database.models import AsyncReadSessionLocal
        from sqlalchemy import text

        async with AsyncReadSessionLocal() as session:
            rows = (await session.execute(
                text(f"""
                    SELECT org_id, period, SUM(usage_usd) as total_usd
                    FROM {SHARD_TABLE}
                    GROUP BY org_id, period
                """),
            )).fetchall()

        if not rows:
            return

        self._total_reconciliations += 1

        try:
            from services.redis_client_wrapper import get_redis_wrapper
            wrapper = get_redis_wrapper()
            if wrapper.health.is_available:
                r = wrapper.get_raw_client()
                if r:
                    pipe = r.pipeline()
                    for row in rows:
                        org_id, period, total = row[0], row[1], float(row[2])
                        cache_key = f"budget:aggregate:{org_id}:{period}"
                        pipe.set(cache_key, str(round(total, 6)), ex=86400 * 35)
                    await asyncio.wait_for(pipe.execute(), timeout=2.0)
        except Exception as exc:
            logger.debug("ShardedCostEnforcer: Redis reconcile failed: %s", exc)

        # Update rollup table (budget_counters) for backward compat
        try:
            from database.models import AsyncSessionLocal
            from sqlalchemy import text as sql_text
            async with AsyncSessionLocal() as session:
                async with session.begin():
                    for row in rows:
                        org_id, period, total = row[0], row[1], float(row[2])
                        await session.execute(
                            sql_text(f"""
                                INSERT INTO {ROLLUP_TABLE} (org_id, period, usage_usd, version_id, updated_at)
                                VALUES (:org_id, :period, :total, 1, NOW())
                                ON CONFLICT (org_id, period) DO UPDATE
                                SET usage_usd = :total, updated_at = NOW()
                            """),
                            {"org_id": org_id, "period": period, "total": total},
                        )
        except Exception as exc:
            logger.debug("ShardedCostEnforcer: rollup update failed: %s", exc)

    async def _sum_shards_from_db(self, org_id: str, period: str) -> float:
        """Direct DB sum across all shards (fallback path)."""
        try:
            from database.models import AsyncReadSessionLocal
            from sqlalchemy import text
            async with AsyncReadSessionLocal() as session:
                result = await session.execute(
                    text(f"""
                        SELECT COALESCE(SUM(usage_usd), 0.0)
                        FROM {SHARD_TABLE}
                        WHERE org_id = :org_id AND period = :period
                    """),
                    {"org_id": org_id, "period": period},
                )
                return float(result.scalar() or 0.0)
        except Exception:
            return 0.0

    # ── Adaptive Shard Scaling ─────────────────────────────────

    def _track_rps(self) -> None:
        """Track request rate for dynamic shard scaling."""
        now = time.time()
        self._request_timestamps.append(now)
        cutoff = now - 60
        self._request_timestamps = [
            t for t in self._request_timestamps if t > cutoff
        ]
        rps = len(self._request_timestamps) / 60.0
        self._maybe_scale_shards(rps)

    def _maybe_scale_shards(self, rps: float) -> None:
        """Scale shard count up/down based on observed request rate."""
        if rps > SCALE_UP_THRESHOLD_RPS and self._num_shards < MAX_SHARD_COUNT:
            old = self._num_shards
            self._num_shards = min(MAX_SHARD_COUNT, self._num_shards * 2)
            if self._num_shards != old:
                logger.info(
                    "ShardedCostEnforcer: scaled UP %d -> %d shards (rps=%.1f)",
                    old, self._num_shards, rps,
                )
        elif rps < SCALE_DOWN_THRESHOLD_RPS and self._num_shards > DEFAULT_SHARD_COUNT:
            old = self._num_shards
            self._num_shards = max(DEFAULT_SHARD_COUNT, self._num_shards // 2)
            if self._num_shards != old:
                logger.info(
                    "ShardedCostEnforcer: scaled DOWN %d -> %d shards (rps=%.1f)",
                    old, self._num_shards, rps,
                )

    # ── Observability ──────────────────────────────────────────

    def stats(self) -> dict:
        rps = len(self._request_timestamps) / 60.0 if self._request_timestamps else 0.0
        return {
            "total_checks": self._total_checks,
            "total_blocks": self._total_blocks,
            "total_debits": self._total_debits,
            "total_reconciliations": self._total_reconciliations,
            "block_rate_pct": round(
                self._total_blocks / max(self._total_checks, 1) * 100, 2
            ),
            "current_shards": self._num_shards,
            "current_rps": round(rps, 1),
            "shard_bounds": {"min": DEFAULT_SHARD_COUNT, "max": MAX_SHARD_COUNT},
            "scale_thresholds": {
                "up_rps": SCALE_UP_THRESHOLD_RPS,
                "down_rps": SCALE_DOWN_THRESHOLD_RPS,
            },
        }


# ── Singleton ──────────────────────────────────────────────────

_enforcer: Optional[ShardedCostEnforcer] = None


def get_sharded_enforcer() -> ShardedCostEnforcer:
    global _enforcer
    if _enforcer is None:
        _enforcer = ShardedCostEnforcer()
    return _enforcer
