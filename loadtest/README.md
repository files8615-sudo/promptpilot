# High-Traffic Validation Harness

This folder provides a repeatable load and resilience test workflow for:

- scalability (throughput vs concurrency)
- latency (p50/p95/p99)
- correctness under load (response invariants)
- failure behavior (recovery from component disruption)

## Prerequisites

- k6 installed and available on `PATH`
- Docker stack running (`docker compose up -d`)
- API available at `http://127.0.0.1:8000`

## Folder Layout

- `k6/analyze_prompt.js`: REST load test for `/analyze-prompt`
- `k6/ws_inline_optimize.js`: WebSocket streaming load test for `/ws/inline-optimize`
- `payloads/*.json`: realistic payload templates per mode/profile
- `run_matrix.ps1`: executes smoke, baseline, stress, spike, soak matrix
- `evaluate_gates.ps1`: computes pass/fail gate matrix from artifacts
- `certify_production.ps1`: one-command production certification runner
- `smoke_runner.py`: fallback REST+WS runner used if `k6` is unavailable
- `fault_injection.ps1`: runs controlled disruption scenarios
- `report_template.md`: final analysis/go-no-go report template
- `results/`: generated JSON summaries and logs

## Step-by-Step Execution

1. One-command bootstrap (recommended on Windows):

```powershell
powershell -ExecutionPolicy Bypass -File .\loadtest\bootstrap_windows.ps1
```

2. Manual path: bring up dependencies:

```powershell
docker compose up -d db redis api worker
```

3. Run smoke:

```powershell
powershell -ExecutionPolicy Bypass -File .\loadtest\run_matrix.ps1 -Profile smoke
```

If `k6` is not installed, `run_matrix.ps1` automatically falls back to `smoke_runner.py`.

4. Run baseline + stress + spike + soak:

```powershell
powershell -ExecutionPolicy Bypass -File .\loadtest\run_matrix.ps1 -Profile all
```

5. Run resilience tests while moderate load is active:

```powershell
powershell -ExecutionPolicy Bypass -File .\loadtest\fault_injection.ps1
```

6. Fill `loadtest/report_template.md` using artifacts in `loadtest/results`.

7. Production-grade certification (single command):

```powershell
powershell -ExecutionPolicy Bypass -File .\loadtest\certify_production.ps1
```

## Metrics to Capture

- API: RPS, p50/p95/p99 latency, 4xx/5xx rate, availability
- WebSocket: first-byte latency, stream completion latency, stream error rate
- System: CPU/memory for `api` and `worker`, Redis memory/latency, DB health
- Correctness: schema validity, required fields (`mode_compliance`), corruption rate

## Correctness Gates

- `best_prompt` must be non-empty
- `mode_compliance.compliance_score` must exist
- `analysis` object must be present for REST path
- no malformed JSON responses
- `compression_report`, `predictability_report`, `auto_fix_report`, and structured `debugger_report` must be present in REST responses
- WS `analysis` and `done` events must include parity fields (`mode_compliance`, `compression_report`, `predictability_report`)

## Certification Artifacts

Expected files in `loadtest/results`:
- `rest_analyze_*.summary.json` and `.log.txt`
- `ws_inline_*.summary.json` and `.log.txt`
- `infra_metrics_*.csv`
- `fault_injection_*.json`
- `gate_matrix_*.json`

