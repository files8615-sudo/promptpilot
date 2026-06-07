**Failure Recovery Workflows**

Worker crash:
- Worker heartbeat key expires. Autoscaler can restart new workers. In-flight active count may be stale; a reconciliation job resets `queue:active_count` if necessary.

Redis outage:
- QueueManager falls back to local in-memory queue. This is best-effort and has limited capacity.
- When Redis returns, queue drains and metrics reconcile.

Poison message handling:
- Repeated failures move message to DLQ. Operators inspect DLQ and can reprocess manually after fixing underlying issue.

Operational playbook:
1. Alert on high DLQ rate and rising `poison:tenant:*` counters.
2. If a single tenant appears poisoned, set `tenant:poisoned:<tenant_id>` to quarantine.
3. For widespread failures, enable `EMERGENCY_KILL` or set `kill:executions` key to stop new executions.
