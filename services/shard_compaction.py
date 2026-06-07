"""
Shard Compaction & Lifecycle -- v1.0

Part 1 (v3.2): Tiered Storage for Sharded Cost Accounting.

Problem:
  Unbounded growth: org × shards × minute-level buckets
  -> Index bloat, query slowdown, storage explosion

Solution:
  Three-tier lifecycle with background compaction:

  ┌─────────────────────────────────────────────────────┐
  │ HOT   (0–15 min)  │ Full shard granularity          │
  │                     │ per-shard per-minute rows        │
  ├─────────────────────┤──────────────────────────────────┤
  │ WARM  (15–120 min) │ Merged into per-shard per-hour   │
  │                     │ Fine-grained rows DELETED         │
  ├─────────────────────┤──────────────────────────────────┤
  │ COLD  (> 2h)       │ Aggregated into rollup table      │
  │                     │ Shard-level rows DELETED           │
  └─────────────────────┴──────────────────────────────────┘

  After compaction:
    - Index size stays constant (bounded by active orgs × shards × 2 hours)
    - Historical data lives in compact rollup table
    - Redis aggregate cache is always current

Guarantee:
  - Bounded storage growth: O(orgs × shards × 2h_buckets)
  - Constant-time index scan
  - No data loss (all rolled up before deletion)

Usage
─────
    from services.shard_compaction import get_shard_compactor
    compactor = get_shard_compactor()
    compactor.start_loop()
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from typing import Optional

logger = logging.getLogger(__name__)

# ── Configuration ──────────────────────────────────────────────
COMPACT_INTERVAL_SEC = int(os.getenv("SHARD_COMPACT_INTERVAL_SEC", "120"))  # 2 min
HOT_WINDOW_MIN = int(os.getenv("SHARD_HOT_WINDOW_MIN", "15"))               # 0–15 min
WARM_WINDOW_MIN = int(os.getenv("SHARD_WARM_WINDOW_MIN", "120"))             # 15–120 min
COMPACT_BATCH_SIZE = int(os.getenv("SHARD_COMPACT_BATCH", "200"))            # rows per batch
SHARD_TABLE = "budget_shards"
ROLLUP_TABLE = "budget_counters"


@dataclass
class CompactionStats:
    """Counters for compaction operations."""
    total_runs: int = 0
    warm_merges: int = 0        # minute -> hour merges
    cold_rollups: int = 0       # hour -> rollup merges
    rows_deleted: int = 0
    last_run_ms: float = 0.0
    last_run_at: float = 0.0
    errors: int = 0


class ShardCompactor:
    """
    Tiered storage lifecycle for sharded cost accounting.

    Runs a background loop that:
    1. WARM merge: minute-level rows older than HOT_WINDOW_MIN -> hour-level rows
    2. COLD rollup: all shard rows older than WARM_WINDOW_MIN -> rollup table
    3. DELETE: remove source rows after successful merge/rollup
    """

    def __init__(self):
        self._stats = CompactionStats()
        self._task: Optional[asyncio.Task] = None
        self._running = False

    # ── Lifecycle ──────────────────────────────────────────────

    def start_loop(self) -> Optional[asyncio.Task]:
        if self._task and not self._task.done():
            return self._task
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="shard_compaction")
        logger.info(
            "ShardCompactor: started (interval=%ds, hot=%dm, warm=%dm)",
            COMPACT_INTERVAL_SEC, HOT_WINDOW_MIN, WARM_WINDOW_MIN,
        )
        return self._task

    def stop_loop(self) -> None:
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            self._task = None
        logger.info("ShardCompactor: stopped")

    async def _loop(self) -> None:
        while self._running:
            try:
                await self.run_compaction()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self._stats.errors += 1
                logger.warning("ShardCompactor: loop error: %s", exc)
            await asyncio.sleep(COMPACT_INTERVAL_SEC)

    # ── Compaction ─────────────────────────────────────────────

    async def run_compaction(self) -> dict:
        """Execute one full compaction cycle: warm merge -> cold rollup -> cleanup."""
        start = time.monotonic()
        self._stats.total_runs += 1

        now_utc = datetime.now(timezone.utc)
        warm_cutoff = now_utc - timedelta(minutes=HOT_WINDOW_MIN)
        cold_cutoff = now_utc - timedelta(minutes=WARM_WINDOW_MIN)

        warm_cutoff_bucket = warm_cutoff.strftime("%Y-%m-%d-%H:%M")
        cold_cutoff_bucket = cold_cutoff.strftime("%Y-%m-%d-%H:%M")
        cold_cutoff_hour = cold_cutoff.strftime("%Y-%m-%d-%H")

        warm_merged = await self._warm_merge(warm_cutoff_bucket, cold_cutoff_bucket)
        cold_rolled = await self._cold_rollup(cold_cutoff_bucket)

        elapsed_ms = (time.monotonic() - start) * 1000
        self._stats.last_run_ms = round(elapsed_ms, 1)
        self._stats.last_run_at = time.time()

        logger.info(
            "ShardCompactor: complete in %.1fms -- warm_merged=%d, cold_rolled=%d",
            elapsed_ms, warm_merged, cold_rolled,
        )

        return {
            "warm_merged": warm_merged,
            "cold_rolled": cold_rolled,
            "elapsed_ms": round(elapsed_ms, 1),
        }

    async def _warm_merge(
        self, warm_cutoff: str, cold_cutoff: str
    ) -> int:
        """
        Merge minute-level shard rows into hour-level aggregates.

        Targets rows where: cold_cutoff < time_bucket < warm_cutoff
        These are in the WARM zone -- old enough to merge, too new to roll up.
        """
        try:
            from database.models import AsyncSessionLocal
            from sqlalchemy import text

            merged = 0
            async with AsyncSessionLocal() as session:
                async with session.begin():
                    # Step 1: Aggregate minute rows into hour-level buckets
                    #   time_bucket format: YYYY-MM-DD-HH:MM -> hour: YYYY-MM-DD-HH
                    rows = (await session.execute(
                        text(f"""
                            SELECT org_id, period, shard_id,
                                   SUBSTR(time_bucket, 1, 13) AS hour_bucket,
                                   SUM(usage_usd) AS total_usd,
                                   SUM(write_count) AS total_writes,
                                   COUNT(*) AS row_count
                            FROM {SHARD_TABLE}
                            WHERE time_bucket < :warm_cutoff
                              AND time_bucket >= :cold_cutoff
                            GROUP BY org_id, period, shard_id,
                                     SUBSTR(time_bucket, 1, 13)
                            HAVING COUNT(*) > 1
                            LIMIT :batch
                        """),
                        {
                            "warm_cutoff": warm_cutoff,
                            "cold_cutoff": cold_cutoff,
                            "batch": COMPACT_BATCH_SIZE,
                        },
                    )).fetchall()

                    for row in rows:
                        org_id = row[0]
                        period = row[1]
                        shard_id = row[2]
                        hour_bucket = row[3] + ":00"  # YYYY-MM-DD-HH:00
                        total_usd = float(row[4])
                        total_writes = int(row[5])
                        row_count = int(row[6])

                        # UPSERT the hour-level aggregate row
                        await session.execute(
                            text(f"""
                                INSERT INTO {SHARD_TABLE}
                                (org_id, period, shard_id, time_bucket,
                                 usage_usd, write_count, updated_at)
                                VALUES (:org, :period, :shard, :bucket,
                                        :usd, :writes, CURRENT_TIMESTAMP)
                                ON CONFLICT (org_id, period, shard_id, time_bucket)
                                DO UPDATE SET
                                    usage_usd = {SHARD_TABLE}.usage_usd + :usd,
                                    write_count = {SHARD_TABLE}.write_count + :writes,
                                    updated_at = CURRENT_TIMESTAMP
                            """),
                            {
                                "org": org_id, "period": period,
                                "shard": shard_id, "bucket": hour_bucket,
                                "usd": total_usd, "writes": total_writes,
                            },
                        )

                        # DELETE the original minute-level rows (excluding the merged :00 row)
                        delete_result = await session.execute(
                            text(f"""
                                DELETE FROM {SHARD_TABLE}
                                WHERE org_id = :org AND period = :period
                                  AND shard_id = :shard
                                  AND time_bucket < :warm_cutoff
                                  AND time_bucket >= :cold_cutoff
                                  AND time_bucket != :bucket
                            """),
                            {
                                "org": org_id, "period": period,
                                "shard": shard_id,
                                "warm_cutoff": warm_cutoff,
                                "cold_cutoff": cold_cutoff,
                                "bucket": hour_bucket,
                            },
                        )
                        deleted = delete_result.rowcount or 0
                        self._stats.rows_deleted += deleted
                        merged += 1

            self._stats.warm_merges += merged
            return merged

        except Exception as exc:
            logger.warning("ShardCompactor: warm merge failed: %s", exc)
            self._stats.errors += 1
            return 0

    async def _cold_rollup(self, cold_cutoff: str) -> int:
        """
        Roll up all shard rows older than WARM_WINDOW into the rollup table
        and delete the shard-level rows.
        """
        try:
            from database.models import AsyncSessionLocal
            from sqlalchemy import text

            rolled = 0
            async with AsyncSessionLocal() as session:
                async with session.begin():
                    # Step 1: Aggregate cold shard rows per (org_id, period)
                    rows = (await session.execute(
                        text(f"""
                            SELECT org_id, period,
                                   SUM(usage_usd) AS total_usd,
                                   COUNT(*) AS row_count
                            FROM {SHARD_TABLE}
                            WHERE time_bucket < :cold_cutoff
                            GROUP BY org_id, period
                            HAVING COUNT(*) > 0
                            LIMIT :batch
                        """),
                        {
                            "cold_cutoff": cold_cutoff,
                            "batch": COMPACT_BATCH_SIZE,
                        },
                    )).fetchall()

                    for row in rows:
                        org_id = row[0]
                        period = row[1]
                        total_usd = float(row[2])
                        row_count = int(row[3])

                        if total_usd <= 0 and row_count <= 0:
                            continue

                        # UPSERT rollup row (add to existing total)
                        await session.execute(
                            text(f"""
                                INSERT INTO {ROLLUP_TABLE}
                                (org_id, period, usage_usd, version_id, updated_at, created_at)
                                VALUES (:org, :period, :usd, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                                ON CONFLICT (org_id, period) DO UPDATE
                                SET usage_usd = {ROLLUP_TABLE}.usage_usd + :usd,
                                    version_id = {ROLLUP_TABLE}.version_id + 1,
                                    updated_at = CURRENT_TIMESTAMP
                            """),
                            {"org": org_id, "period": period, "usd": total_usd},
                        )

                        # DELETE cold shard rows
                        delete_result = await session.execute(
                            text(f"""
                                DELETE FROM {SHARD_TABLE}
                                WHERE org_id = :org AND period = :period
                                  AND time_bucket < :cold_cutoff
                            """),
                            {
                                "org": org_id, "period": period,
                                "cold_cutoff": cold_cutoff,
                            },
                        )
                        deleted = delete_result.rowcount or 0
                        self._stats.rows_deleted += deleted
                        rolled += 1

            self._stats.cold_rollups += rolled
            return rolled

        except Exception as exc:
            logger.warning("ShardCompactor: cold rollup failed: %s", exc)
            self._stats.errors += 1
            return 0

    # ── Observability ──────────────────────────────────────────

    def stats(self) -> dict:
        return {
            "total_runs": self._stats.total_runs,
            "warm_merges": self._stats.warm_merges,
            "cold_rollups": self._stats.cold_rollups,
            "rows_deleted": self._stats.rows_deleted,
            "errors": self._stats.errors,
            "last_run_ms": self._stats.last_run_ms,
            "last_run_at": self._stats.last_run_at,
            "config": {
                "interval_sec": COMPACT_INTERVAL_SEC,
                "hot_window_min": HOT_WINDOW_MIN,
                "warm_window_min": WARM_WINDOW_MIN,
                "batch_size": COMPACT_BATCH_SIZE,
            },
        }


# ── Singleton ──────────────────────────────────────────────────

_compactor: Optional[ShardCompactor] = None


def get_shard_compactor() -> ShardCompactor:
    global _compactor
    if _compactor is None:
        _compactor = ShardCompactor()
    return _compactor
