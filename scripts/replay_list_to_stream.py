"""Replay jobs from list-based partitions into Redis Streams.

Usage:
  REDIS_URL=redis://localhost:6379 python scripts/replay_list_to_stream.py --dry-run

The script reads from partitioned list keys (queue:prompt_jobs:part{n}) and XADDs
entries into the stream specified by STREAM_QUEUE_KEY. It uses an idempotency key
(`replayer:job:{job_id}`) to avoid double replays.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import logging
import os
import time
from typing import Optional

logger = logging.getLogger("replayer")

STREAM_KEY = os.getenv("STREAM_QUEUE_KEY", "stream:prompt_jobs")
PARTITION_COUNT = int(os.getenv("QUEUE_PARTITION_COUNT", "4"))
IDEMPOTENCY_PREFIX = os.getenv("REPLAYER_IDEMPOTENCY_PREFIX", "replayer:job:")


async def _get_redis():
    from shared_state import get_redis_client
    return get_redis_client()


async def replay_one(redis, partition_key: str, dry_run: bool = True) -> Optional[str]:
    # RPOP to preserve FIFO order when pushing to a stream (pop from tail)
    val = await redis.rpop(partition_key)
    if not val:
        return None
    if isinstance(val, bytes):
        val = val.decode()
    try:
        job = json.loads(val)
    except Exception:
        # If the payload is not JSON, wrap it
        job = {"job_id": None, "payload": val}

    job_id = job.get("job_id") or job.get("id") or job.get("payload", None)
    # detect enqueued timestamp from common keys
    enqueued_ts = None
    for k in ("enqueued_at", "enqueuedAt", "created_at", "ts", "timestamp"):
        if k in job:
            try:
                enqueued_ts = float(job.get(k))
                break
            except Exception:
                pass
    idkey = f"{IDEMPOTENCY_PREFIX}{job_id}"
    # Use SETNX to ensure we only replay once
    got = await redis.setnx(idkey, str(time.time()))
    if not got:
        logger.info("replayer: skipping already-replayed job %s", job_id)
        return None

    if dry_run:
        # undo the pop by pushing back to head (LPUSH)
        await redis.lpush(partition_key, val)
        logger.info("replayer: dry-run would replay job %s from %s", job_id, partition_key)
        return job_id
    # If grace window is in effect (set by caller via global variable), skip recent items
    gw = int(os.getenv('REPLAYER_GRACE_WINDOW', '0'))
    if gw and enqueued_ts:
        try:
            if time.time() - enqueued_ts < gw:
                # put back and skip
                await redis.lpush(partition_key, val)
                logger.info("replayer: skipping recent job %s (within grace window %ds)", job_id, gw)
                return None
        except Exception:
            pass

    # XADD to stream
    fields = {
        "job_id": job.get("job_id") or job_id or "",
        "tenant_id": job.get("tenant_id", "global"),
        "payload": json.dumps(job.get("payload", job)),
        "replayed_at": str(time.time()),
    }
    xid = await redis.xadd(STREAM_KEY, fields)
    logger.info("replayer: replayed job %s -> %s", job_id, xid)
    return xid


async def replay_all(dry_run: bool = True, batch: int = 100, grace_window: int = 0, report_file: Optional[str] = None):
    redis = await _get_redis()
    total = 0
    rows = []
    for p in range(PARTITION_COUNT):
        key = f"queue:prompt_jobs:part{p}"
        # attempt up to `batch` replays per partition
        for _ in range(batch):
            xid = await replay_one(redis, key, dry_run=dry_run)
            if xid is None:
                break
            total += 1
            rows.append({
                'job_id': xid,
                'partition': p,
                'status': 'dry-run' if dry_run else 'replayed',
                'timestamp': time.time(),
            })
    logger.info("replayer: done. total=%d (dry_run=%s)", total, dry_run)
    if report_file and rows:
        try:
            with open(report_file, 'w', newline='', encoding='utf-8') as fh:
                writer = csv.DictWriter(fh, fieldnames=['job_id', 'partition', 'status', 'timestamp'])
                writer.writeheader()
                for r in rows:
                    writer.writerow(r)
            logger.info('replayer: report written to %s', report_file)
        except Exception:
            logger.exception('replayer: failed to write report file')
    return total


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="Don't modify queues; just report")
    parser.add_argument("--batch", type=int, default=100, help="Max items per partition")
    parser.add_argument("--grace-window", type=int, default=0, help="Skip items enqueued within the last N seconds")
    parser.add_argument("--report-file", type=str, default=None, help="Write CSV report of replayed items")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO)
    asyncio.run(replay_all(dry_run=args.dry_run, batch=args.batch, grace_window=args.grace_window, report_file=args.report_file))


if __name__ == '__main__':
    main()
