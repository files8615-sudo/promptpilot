# High-Traffic Load Tests (`tests/load`)

This suite extends the basic validation runner with a high-traffic profile for local Docker at about 1000 RPS.

## What It Runs

- `baseline_staged`: stepped baseline at `100 -> 300 -> 600 -> 1000 RPS`.
- `ramp_hold`: ramp to target traffic and hold.
- `spike`: short burst above baseline to test recovery.
- `soak`: longer sustained run to check stability and drift.

All phases hit `POST /analyze-prompt` and apply SLO gates from `tests/load/config.json`.

Default behavior is baseline-first:

- only `baseline_staged` is enabled by default
- heavier phases (`ramp_hold`, `spike`, `soak`) are disabled by default
- if enabled, heavy phases run only when `baseline_staged` passes (controlled by `require_baseline_pass_for_heavy_phases`)

## Pass/Fail Gates (Default)

- `p95` latency <= `1200ms`
- `p99` latency <= `2500ms`
- error rate <= `1%`
- queue acceptance rate >= `98%`

## Prerequisites

- Docker Desktop running
- `docker compose` stack available from repo root
- `k6` installed and on `PATH`

## Usage

```powershell
# Functional checks only (fast path, default)
python .\run_all_tests.py

# Functional + high-traffic suite
python .\run_all_tests.py --with-load

# Use a custom config file
python .\run_all_tests.py --with-load --load-config .\tests\load\config.json
```

## Output Artifacts

Results are written to `tests/reports/load/`:

- `latest_load_report.json`: consolidated suite verdict
- `<phase>_*.summary.json`: raw k6 summary per phase
- `<phase>_*.k6.log.txt`: stdout/stderr per phase
- `docker_stats_*.csv`: periodic Docker resource snapshots
- `redis_info_*.log`: periodic Redis `INFO stats` snapshots
