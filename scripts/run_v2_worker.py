from __future__ import annotations

import argparse
import asyncio
import os

from workers.arq_worker import run_worker


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run v2 async prompt worker")
    parser.add_argument(
        "--queue",
        default="fast",
        choices=["fast", "heavy", "optimization"],
        help="Queue to consume",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=None,
        help="Override V2_WORKER_CONCURRENCY for this process",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.concurrency is not None and args.concurrency > 0:
        os.environ["V2_WORKER_CONCURRENCY"] = str(args.concurrency)
    asyncio.run(run_worker(args.queue))


if __name__ == "__main__":
    main()
