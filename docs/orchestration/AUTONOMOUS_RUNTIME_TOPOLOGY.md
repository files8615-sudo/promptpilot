# Autonomous Runtime Topology

This document outlines the distributed execution environment that supports multi-agent autonomous orchestration.

## High-Level Topology

The system transitions from independent, stateless worker execution to a unified **Directed Acyclic Graph (DAG)** topology. Agents are no longer isolated; they exist as nodes in a dependency graph.

### 1. DAGEngine (`dag_engine.py`)
- Responsible for parsing dynamic task plans into execution nodes and edges.
- Uses **Kahn's Algorithm** to topologically sort the graph and execute independent branches in parallel.
- Provides cycle-detection to prevent infinite execution loops.

### 2. WorkflowScheduler (`scheduler.py`)
- Interfaces with the `DistributedScheduler` to assign batches of DAG nodes to regional LLM workers based on data residency, active-active capacity, and latency metrics.
- Pushes execution jobs to regional Kafka queues.

### 3. LineageTracker (`lineage.py`)
- Appends cryptographic hashes of `input_state` and `output_state` to the enterprise CockroachDB ledger.
- This creates an immutable execution lineage, proving which agent modified what data at what timestamp.
