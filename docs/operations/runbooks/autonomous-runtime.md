# Runbook: Autonomous Runtime

## Purpose
This runbook covers the operation, monitoring, and incident response for the Autonomous Orchestration Engine.

---

## Key Files

| File | Purpose |
|------|---------|
| `autonomous_orchestration/engine/executor.py` | AsyncDAGExecutor — primary workflow runner |
| `autonomous_orchestration/engine/dag_engine.py` | DAGEngine — topological sort |
| `autonomous_orchestration/engine/agent_registry.py` | AgentRegistry — task dispatch table |
| `autonomous_orchestration/state/checkpoint.py` | StateCheckpointer — WAL persistence |
| `autonomous_orchestration/supervision/supervisor.py` | SupervisionTree — retry + escalation |
| `services/replay/wal_writer.py` | WALWriter — crash-safe event log |
| `services/replay/wal_reader.py` | WALReader — crash recovery reader |
| `services/replay/replay_coordinator.py` | ReplayCoordinator — deterministic replay |

---

## Monitoring Dashboards

- **Active Workflows**: Grafana → `ai-runtime → Active Workflows` panel
- **Node P99 Latency**: OTel trace spans with `dag.node.*` operation names
- **Supervision Events**: Redis Streams → `policy:audit:all` (via `XREVRANGE`)
- **WAL Size**: File system metric on `WAL_DIR` (alert if > 1GB)

### Key Prometheus Metrics

```promql
# Active workflow count
ai_runtime_active_workflows

# Node execution duration P99
histogram_quantile(0.99, rate(dag_node_duration_ms_bucket[5m]))

# Supervision escalations per hour
increase(supervision_escalations_total[1h])
```

---

## Incident Playbooks

### P1: Workflow Stuck / Not Completing

**Symptom**: Active workflow count increases, completed_nodes not incrementing.

**Diagnosis**:
```python
# Check active workflows
from autonomous_orchestration.engine.executor import AsyncDAGExecutor
print(AsyncDAGExecutor.get_active_workflows())
```

**Remediation**:
1. Check node retry status: search logs for `[{workflow_id}] Node '{node_id}' failed`
2. If retries exhausted, check for escalation in `workflow.escalation` NATS subject
3. If budget exceeded: `ExecutionBudgetExceeded` will be in logs
4. Manual recovery: use WALReader to read last committed state, then re-trigger

---

### P2: Crash Recovery / Pod Restart

**Symptom**: Pod restarted, active workflows lost from memory.

**Recovery Procedure**:
```python
from services.replay.wal_reader import WALReader
from services.replay.replay_coordinator import ReplayCoordinator

reader = WALReader()
workflows = reader.list_workflows()
print(f"Found {len(workflows)} workflows to recover: {workflows}")

coordinator = ReplayCoordinator()
for wf_id in workflows:
    state = reader.get_last_committed_state(wf_id)
    print(f"  {wf_id}: {state}")
    # Optionally trigger replay if workflow was in-flight
```

**Automated recovery**: The startup hook in `api.py` will call this on `startup` event.

---

### P3: Non-Determinism Detected in Replay

**Symptom**: ReplayCoordinator logs `Non-determinism in node` warnings.

**Diagnosis**:
```python
report = coordinator.get_determinism_report(results)
print(f"Determinism score: {report['determinism_score']}")
print(f"Non-deterministic nodes: {report['non_deterministic']}")
```

**Remediation**:
1. Identify which nodes have non-deterministic behavior
2. Ensure task functions use seeded random / deterministic time mocks in replay
3. If external API calls differ: add idempotency keys to upstream requests

---

### P4: Supervision Escalation Fired

**Symptom**: `HUMAN ESCALATION REQUIRED` in logs, escalation webhook called.

**Action**:
1. Review escalation payload (workflow_id, node_id, failure list)
2. Decide: approve manual remediation or reject and trigger rollback
3. Send decision via `POST /api/command-center/escalations/{id}/approve`

---

## Configuration Reference

```bash
# WAL directory (use persistent volume in K8s)
export WAL_DIR=/data/execution_wal

# Checkpoint directory
export CHECKPOINT_DIR=/data/autonomous_wal

# Budget per workflow (seconds)
export MAX_WORKFLOW_DURATION_SEC=300

# Max retries per node
export MAX_NODE_RETRIES=3

# Escalation webhook (PagerDuty / Slack)
export ESCALATION_WEBHOOK_URL=https://hooks.slack.com/...
```
