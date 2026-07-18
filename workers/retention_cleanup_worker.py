"""
Data Retention Cleanup Worker

Runs periodic cleanup of expired prompt_analyses records based on retention policy.

Schedule:
- Runs every 6 hours
- Processes up to 1000 records per run
- Respects legal holds
- Logs all deletions for audit

Usage:
    python -m workers.retention_cleanup_worker
"""
import asyncio
import logging
import sys
import os
from datetime import datetime, timezone

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.retention.retention_policy import get_retention_engine

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)


async def run_cleanup_cycle(dry_run: bool = False):
    """Run a single cleanup cycle."""
    logger.info("Starting retention cleanup cycle (dry_run=%s)", dry_run)

    engine = get_retention_engine()

    try:
        stats = await engine.cleanup_expired_prompts(
            dry_run=dry_run,
            limit=1000,
        )

        logger.info(
            "Retention cleanup completed: deleted=%d skipped_legal_hold=%d errors=%d",
            stats["deleted"],
            stats["skipped_legal_hold"],
            stats["errors"],
        )

        return stats

    except Exception as exc:
        logger.error("Retention cleanup failed: %s", exc, exc_info=True)
        raise


async def worker_loop(interval_seconds: int = 21600, dry_run: bool = False):
    """
    Run cleanup worker in continuous loop.

    Args:
        interval_seconds: Seconds between cleanup runs (default: 6 hours)
        dry_run: If True, only log what would be deleted
    """
    logger.info(
        "Retention cleanup worker started (interval=%ds, dry_run=%s)",
        interval_seconds,
        dry_run,
    )

    while True:
        try:
            await run_cleanup_cycle(dry_run=dry_run)
        except Exception as exc:
            logger.error("Cleanup cycle failed: %s", exc, exc_info=True)

        # Wait for next cycle
        logger.info("Sleeping for %d seconds until next cleanup", interval_seconds)
        await asyncio.sleep(interval_seconds)


async def main():
    """Main entry point."""
    import argparse

    parser = argparse.ArgumentParser(description="Data retention cleanup worker")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Only log what would be deleted, don't actually delete",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run once and exit (for cron jobs)",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=21600,
        help="Seconds between cleanup runs (default: 21600 = 6 hours)",
    )

    args = parser.parse_args()

    if args.once:
        # Run once and exit
        stats = await run_cleanup_cycle(dry_run=args.dry_run)
        logger.info("One-shot cleanup completed: %s", stats)
    else:
        # Run continuously
        await worker_loop(interval_seconds=args.interval, dry_run=args.dry_run)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Retention cleanup worker stopped by user")
        sys.exit(0)
    except Exception as exc:
        logger.error("Worker crashed: %s", exc, exc_info=True)
        sys.exit(1)
