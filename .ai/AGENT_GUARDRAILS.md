# AI Agent Operating System Rules

## Forbidden Edits
1. Do NOT modify JWT validation logic without explicit human approval.
2. Do NOT remove `request_id` from any telemetry payload.
3. Do NOT downgrade database transaction isolation levels.
4. Do NOT use `print()` for logging; use structured `logger.info()`.

## Mandatory Testing Protocols
- Any change to `engine.py` MUST be accompanied by updates to `test_route.py` and `test_payments_routing.py`.
- Run `pytest tests/billing/` before proposing any changes to `plan_config.py`.

## Routing Modification Protocol
- When adding a new provider, you MUST implement `predict_latency`, `estimate_cost`, and `stream_generator` in the adapter.
- Update `provider_registry.py` and `LATENCY_SLO_MS` constraints.