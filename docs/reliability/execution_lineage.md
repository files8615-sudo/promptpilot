**Execution Lineage & Tracing**

Design:
- Each submitted job includes `trace_id` (synthesized if missing) and `parent_id` for lineage.
- The queue manager preserves `trace_id` and writes it into job metadata for downstream workers.
- Attestation and metrics include `trace_id` to correlate request -> queue -> worker -> execution.

Observability:
- Instrument traces across queue operations (enqueue, dequeue, process, DLQ) and record events to distributed tracing backend (OpenTelemetry optional integration exists).
