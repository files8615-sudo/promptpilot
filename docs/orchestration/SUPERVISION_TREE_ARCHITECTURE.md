# Supervision Tree Architecture

Inspired by Erlang OTP (Open Telecom Platform), the Autonomous Orchestration Engine utilizes hierarchical supervision trees to ensure extreme resilience and self-healing.

## Core Concepts

1. **Let it Crash:** We do not attempt to catch every possible hallucination or exception within the agent's prompt logic. If an agent loops infinitely or fails an output schema, it crashes.
2. **Supervisors:** Every agent is wrapped in a `SupervisorTree`. The supervisor does not execute tasks; it monitors the child agent.

## Components

### `SupervisorTree` (`supervisor.py`)
- Monitors for anomalies, timeout thresholds, and token budget exhaustion.
- Enforces an exponential backoff retry strategy up to a `max_retries` threshold.

### `RecoveryWorkflow` (`recovery.py`)
- If the supervisor exhausts its retries, the agent is considered terminally crashed.
- The `RecoveryWorkflow` is invoked to perform an **Autonomous Rollback**.
- It interacts with the `StateCheckpointer` to revert the workflow's shared memory back to the last known good state, undoing side-effects before escalating the failure to human operators.
