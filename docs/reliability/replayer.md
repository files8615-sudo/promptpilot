Replayer: list -> stream migration utility
=========================================

Purpose
-------
Move existing list-based queue entries into Redis Streams during a migration window.

Usage
-----
- Ensure Redis is reachable via your app's shared_state.get_redis_client().
- Run the script from the repo root:

  REDIS_URL=redis://redis:6379 python scripts/replay_list_to_stream.py --dry-run

- Once satisfied, run without --dry-run to perform the migration.

Behavior
--------
- Reads from partitioned keys `queue:prompt_jobs:part{n}`.
- Uses `SETNX` with key `replayer:job:{job_id}` to avoid replaying the same job twice.
- Adds entries to the stream `stream:prompt_jobs` with `XADD`.
- Default batch is 100 items per partition; configurable via the `--batch` flag.

New options
-----------
- `--grace-window N` : skip items that were enqueued within the last N seconds (useful to avoid racing live traffic)
- `--report-file path.csv` : write a CSV report of replayed items with columns `job_id, partition, status, timestamp`

Operational notes
-----------------
- Run the replayer from a single operator process to avoid contention during the initial migration.
- Monitor stream length, XPENDING, and consumer lag while migrating.
- After migration, consider trimming lists or keeping them for an audit window.

***
