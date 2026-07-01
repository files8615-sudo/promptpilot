# Operations SLO and Monitoring

## SLO Targets (Code as Truth)
*Note: The definitive source of truth for all SLOs is now `services/reliability/slo_catalog.py`.*
- API availability (inference): 99.9%
- API availability (billing): 99.99%
- p95 analyze latency: <= 2500ms (excluding external provider delays)
- Error budget burn alerts: > 5x (1h) or > 2x (6h)


## Alert Thresholds
- 5xx > 2% for 5 minutes
- p95 latency > 3000ms for 10 minutes
- Queue/worker failures > 5 in 10 minutes
- Auth failures spike > 3x baseline

## Dashboards
- Request rate, error rate, latency
- Provider success/failure by model
- Quota consumption per plan/org
- A/B experiments throughput and winner confidence

## Incident Automation
- Trigger on-call paging on critical alerts
- Link incident to rollback playbook and latest deploy version
- Require postmortem within 24 hours

## High-Traffic Validation Runbook
- Execute load matrix with `loadtest/run_matrix.ps1` before major releases.
- Collect infra snapshots using `loadtest/collect_metrics.ps1` during baseline and stress runs.
- Run resilience sequence with `loadtest/fault_injection.ps1` to verify recovery behavior.
- Evaluate release gates with `loadtest/evaluate_gates.ps1`.
- For end-to-end certification, run `loadtest/certify_production.ps1`.

## Release Gate (Load)
- Correctness failure rate <= 0.5%
- p95 analyze latency within profile SLA and no sustained >3% error rate
- Recovery to normal SLO within agreed MTTR after API/Redis/DB/worker disruptions
- Produce final assessment using `loadtest/report_template.md`

## Production Validation Gate Matrix
- Gate A (REST contract): `best_prompt`, `analysis`, `mode_compliance`, `compression_report`, `predictability_report`, `auto_fix_report`, and `debugger_report` must be present and typed correctly in >= 99% responses.
- Gate B (WS contract parity): `analysis` and `done` events must both include `mode_compliance`, `compression_report`, and `predictability_report`; parity failures must be 0%.
- Gate C (latency): profile thresholds:
  - smoke p95 <= 3000ms
  - baseline p95 <= 3000ms
  - stress p95 <= 4500ms
  - spike p95 <= 5000ms
  - soak p95 <= 3500ms
- Gate D (error rate): `http_req_failed < 3%`, stream error rate < 3%, and no sustained 5xx > 2% for 5 minutes.
- Gate E (corruption): known stream-corruption signatures must remain 0.
- Gate F (recovery): API/Redis/worker/DB disruptions recover to normal checks within MTTR <= 180s each.
- Gate G (memory): no OOM/restart events and no monotonic growth > 25% over 30 minutes at steady load.

## Simple Pre-Deploy Checklist (Measured)
- k6 run completed locally: smoke + baseline + stress profiles finish without harness failure.
- Mock vs real LLM comparison completed:
  - p95 latency delta <= 35%
  - correctness rate delta <= 1.0 percentage point
  - error rate delta <= 1.0 percentage point
- Latency breakdown available in report:
  - REST `/analyze-prompt` p50/p95/p99
  - WS first-chunk p50/p95
  - WS completion p50/p95
- Stability at 200+ users:
  - success rate >= 97%
  - correctness rate >= 99%
  - no sustained 5xx > 2% for 5 minutes
- Memory behavior acceptable:
  - no OOM/restart events during stress + soak
  - no monotonic memory growth > 25% over 30 minutes at steady load
