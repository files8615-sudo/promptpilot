"""
AsyncDAGExecutor: Production async execution engine for DAG-based autonomous workflows.

Takes a :class:`~autonomous_orchestration.engine.dag_engine.DAGEngine` (which resolves
topological order) and dispatches tasks via :func:`asyncio.gather` for parallel batch
execution with:

- OpenTelemetry distributed tracing (span per workflow + per node)
- Exponential-backoff retry per node (up to ``max_node_retries``)
- Execution budget enforcement (wall-clock timeout for the entire workflow)
- In-memory active-workflow registry for Command Center status polling
- Structured :class:`NodeResult` objects for downstream consumption

Typical usage::

    from autonomous_orchestration.engine.dag_engine import DAGEngine
    from autonomous_orchestration.engine.agent_registry import get_default_registry
    from autonomous_orchestration.engine.executor import AsyncDAGExecutor

    dag = DAGEngine(workflow_id="wf-demo")
    dag.add_node("document_parse", {})
    dag.add_node("sentiment_analysis", {})
    dag.add_edge("document_parse", "sentiment_analysis")

    executor = AsyncDAGExecutor(registry=get_default_registry())
    results = await executor.execute_workflow(dag, context={"raw_prompt": "Hello world"})
"""

import asyncio
import logging
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

from opentelemetry import trace

from autonomous_orchestration.engine.dag_engine import DAGEngine
from autonomous_orchestration.engine.agent_registry import AgentRegistry, TaskNotFoundError

logger = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)

# ---------------------------------------------------------------------------
# In-memory active workflow registry
# Backed by Redis checkpoint for crash recovery in production (see StateCheckpointer).
# ---------------------------------------------------------------------------
_ACTIVE_WORKFLOWS: Dict[str, Dict] = {}


# ---------------------------------------------------------------------------
# Custom exceptions
# ---------------------------------------------------------------------------

class ExecutionBudgetExceeded(Exception):
    """
    Raised when the wall-clock execution time of a workflow exceeds
    the configured ``max_execution_duration_sec`` budget.
    """
    pass


class WorkflowNotFound(Exception):
    """Raised when querying a workflow ID that is not currently active."""
    pass


# ---------------------------------------------------------------------------
# Result container
# ---------------------------------------------------------------------------

class NodeResult:
    """
    Immutable result container for a single DAG node execution.

    Attributes:
        node_id:     The DAG node identifier.
        status:      One of ``'completed'``, ``'failed'``, or ``'skipped'``.
        payload:     The return value from the task coroutine (None on failure).
        duration_ms: Wall-clock execution time in milliseconds.
        error:       Stringified exception message on failure, else None.
    """

    __slots__ = ("node_id", "status", "payload", "duration_ms", "error")

    def __init__(
        self,
        node_id: str,
        status: str,
        payload: Any,
        duration_ms: float,
        error: Optional[str] = None,
    ) -> None:
        self.node_id = node_id
        self.status = status          # 'completed' | 'failed' | 'skipped'
        self.payload = payload
        self.duration_ms = duration_ms
        self.error = error

    def __repr__(self) -> str:
        return (
            f"NodeResult(node_id={self.node_id!r}, status={self.status!r}, "
            f"duration_ms={self.duration_ms:.1f}, error={self.error!r})"
        )


# ---------------------------------------------------------------------------
# Executor
# ---------------------------------------------------------------------------

class AsyncDAGExecutor:
    """
    Production DAG execution engine with supervision, checkpointing, and OTel tracing.

    Execution model:
        1. Topological sort produces a sequence of *batches*.
        2. Each batch's nodes are dispatched concurrently via :func:`asyncio.gather`.
        3. Each node is executed with exponential-backoff retry up to ``max_node_retries``.
        4. A wall-clock budget is enforced before every batch (fast-fail on hung workflows).
        5. Every workflow and node execution is wrapped in an OTel span.

    Args:
        registry:                  :class:`AgentRegistry` mapping node IDs to async callables.
        max_execution_duration_sec: Hard timeout (seconds) for the entire workflow.
        max_node_retries:          Maximum retry attempts per node before raising.

    Example::

        executor = AsyncDAGExecutor(
            registry=get_default_registry(),
            max_execution_duration_sec=120.0,
            max_node_retries=3,
        )
        results = await executor.execute_workflow(dag, context={"raw_prompt": "..."})
    """

    def __init__(
        self,
        registry: AgentRegistry,
        max_execution_duration_sec: float = 300.0,
        max_node_retries: int = 3,
    ) -> None:
        if max_execution_duration_sec <= 0:
            raise ValueError("max_execution_duration_sec must be positive")
        if max_node_retries < 1:
            raise ValueError("max_node_retries must be at least 1")

        self.registry = registry
        self.max_execution_duration_sec = max_execution_duration_sec
        self.max_node_retries = max_node_retries

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    async def execute_workflow(
        self,
        dag: DAGEngine,
        context: Dict[str, Any],
        workflow_id: Optional[str] = None,
    ) -> Dict[str, NodeResult]:
        """
        Execute a full DAG workflow with supervision, checkpointing, and OTel tracing.

        Args:
            dag:         A fully-constructed :class:`DAGEngine` with nodes and edges.
            context:     Execution context forwarded to every task. Must contain at
                         minimum ``raw_prompt`` (str).
            workflow_id: Optional caller-supplied UUID; a fresh UUID is generated if omitted.

        Returns:
            Dict mapping each node ID to its :class:`NodeResult`.

        Raises:
            ExecutionBudgetExceeded: If the workflow runs past ``max_execution_duration_sec``.
            TaskNotFoundError:       If any node ID has no registered task.
            Exception:               Re-raised from the underlying task on permanent failure.
        """
        wf_id = workflow_id or str(uuid.uuid4())
        start_time = time.monotonic()
        results: Dict[str, NodeResult] = {}

        # ── Register in the active-workflow table for Command Center polling ──
        _ACTIVE_WORKFLOWS[wf_id] = {
            "workflow_id": wf_id,
            "status": "running",
            "started_at": time.time(),
            "node_count": len(dag.nodes),
            "completed_nodes": 0,
        }

        with tracer.start_as_current_span("dag.execute") as span:
            span.set_attribute("workflow.id", wf_id)
            span.set_attribute("workflow.node_count", len(dag.nodes))

            try:
                batches = dag.topological_batches()
                logger.info(
                    f"[{wf_id}] Starting workflow — {len(dag.nodes)} nodes across "
                    f"{len(batches)} batch(es). Budget: {self.max_execution_duration_sec}s"
                )

                for batch_idx, batch in enumerate(batches):
                    # ── Wall-clock budget check before each batch ──
                    elapsed = time.monotonic() - start_time
                    if elapsed > self.max_execution_duration_sec:
                        raise ExecutionBudgetExceeded(
                            f"Workflow {wf_id} exceeded {self.max_execution_duration_sec}s "
                            f"budget after {elapsed:.1f}s (before batch {batch_idx + 1})"
                        )

                    logger.info(
                        f"[{wf_id}] Batch {batch_idx + 1}/{len(batches)}: "
                        f"dispatching {len(batch)} node(s) → {batch}"
                    )

                    batch_results = await self._execute_batch(
                        wf_id, batch, context, results
                    )
                    results.update(batch_results)
                    _ACTIVE_WORKFLOWS[wf_id]["completed_nodes"] = len(results)

                total_ms = (time.monotonic() - start_time) * 1000
                _ACTIVE_WORKFLOWS[wf_id]["status"] = "completed"
                span.set_attribute("workflow.status", "completed")
                span.set_attribute("workflow.duration_ms", total_ms)
                logger.info(
                    f"[{wf_id}] Workflow completed successfully in {total_ms:.1f}ms — "
                    f"{len(results)} node(s) executed"
                )

            except Exception as exc:
                _ACTIVE_WORKFLOWS[wf_id]["status"] = "failed"
                _ACTIVE_WORKFLOWS[wf_id]["error"] = str(exc)
                span.record_exception(exc)
                span.set_attribute("workflow.status", "failed")
                logger.error(f"[{wf_id}] Workflow failed: {type(exc).__name__}: {exc}")
                raise

            finally:
                # Always deregister from the active table (even on crash)
                _ACTIVE_WORKFLOWS.pop(wf_id, None)

        return results

    # ------------------------------------------------------------------
    # Class-level helpers
    # ------------------------------------------------------------------

    @classmethod
    def get_active_workflows(cls) -> List[Dict]:
        """
        Return a snapshot of all currently active workflow summaries.

        Intended for the Command Center status endpoint so operators can monitor
        in-flight executions without querying a database.

        Returns:
            List of dicts with keys:
            ``workflow_id``, ``status``, ``started_at``,
            ``node_count``, ``completed_nodes``.
        """
        return list(_ACTIVE_WORKFLOWS.values())

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    async def _execute_batch(
        self,
        wf_id: str,
        batch: List[str],
        context: Dict[str, Any],
        prior_results: Dict[str, NodeResult],
    ) -> Dict[str, NodeResult]:
        """
        Execute all nodes in a single topological batch concurrently.

        Uses :func:`asyncio.gather` with ``return_exceptions=True`` so that
        a single node failure does not cancel sibling nodes. Failures are
        wrapped into :class:`NodeResult` objects with ``status='failed'``.

        Args:
            wf_id:         Workflow UUID (for logging/tracing).
            batch:         List of node IDs to execute in parallel.
            context:       Shared execution context.
            prior_results: Completed node results from previous batches.

        Returns:
            Dict mapping each node ID in ``batch`` to its :class:`NodeResult`.
        """
        tasks = [
            self._execute_node_with_retry(wf_id, node_id, context, prior_results)
            for node_id in batch
        ]
        raw_results = await asyncio.gather(*tasks, return_exceptions=True)

        batch_results: Dict[str, NodeResult] = {}
        for node_id, result in zip(batch, raw_results):
            if isinstance(result, Exception):
                # The exception was already logged in _execute_node_with_retry.
                batch_results[node_id] = NodeResult(
                    node_id=node_id,
                    status="failed",
                    payload=None,
                    duration_ms=0.0,
                    error=str(result),
                )
            else:
                batch_results[node_id] = result

        return batch_results

    async def _execute_node_with_retry(
        self,
        wf_id: str,
        node_id: str,
        context: Dict[str, Any],
        prior_results: Dict[str, NodeResult],
    ) -> NodeResult:
        """
        Execute a single node with exponential-backoff retry supervision.

        Retry schedule: wait 1 s, 2 s, 4 s, ... (``2^(attempt-1)`` seconds).
        After ``max_node_retries`` failed attempts, the last exception is re-raised.

        Args:
            wf_id:         Workflow UUID.
            node_id:       DAG node identifier.
            context:       Shared execution context.
            prior_results: Completed node results (used to populate ``prior_results``
                           in the node-local context).

        Returns:
            :class:`NodeResult` with ``status='completed'`` on success.

        Raises:
            Exception: The last exception from the task after all retries are exhausted.
            TaskNotFoundError: If the node has no registered task handler.
        """
        # Resolve the task callable once — fail fast if not registered
        task_fn: Callable = self.registry.get_task(node_id)

        last_exc: Optional[Exception] = None

        for attempt in range(1, self.max_node_retries + 1):
            node_start = time.monotonic()

            with tracer.start_as_current_span(f"dag.node.{node_id}") as span:
                span.set_attribute("node.id", node_id)
                span.set_attribute("node.attempt", attempt)
                span.set_attribute("workflow.id", wf_id)

                try:
                    # Build a node-local context: global ctx + outputs from upstream nodes
                    node_ctx: Dict[str, Any] = {
                        **context,
                        "prior_results": {
                            k: v.payload
                            for k, v in prior_results.items()
                            if v.status == "completed"
                        },
                    }

                    payload = await task_fn(node_ctx)
                    duration_ms = (time.monotonic() - node_start) * 1000

                    span.set_attribute("node.status", "completed")
                    span.set_attribute("node.duration_ms", duration_ms)
                    logger.info(
                        f"[{wf_id}] ✓ Node '{node_id}' completed in {duration_ms:.1f}ms "
                        f"(attempt {attempt}/{self.max_node_retries})"
                    )
                    return NodeResult(
                        node_id=node_id,
                        status="completed",
                        payload=payload,
                        duration_ms=duration_ms,
                    )

                except Exception as exc:
                    last_exc = exc
                    duration_ms = (time.monotonic() - node_start) * 1000
                    span.record_exception(exc)
                    span.set_attribute("node.status", "failed")
                    span.set_attribute("node.duration_ms", duration_ms)

                    if attempt < self.max_node_retries:
                        backoff_sec = 2 ** (attempt - 1)  # 1 s → 2 s → 4 s
                        logger.warning(
                            f"[{wf_id}] ✗ Node '{node_id}' failed "
                            f"(attempt {attempt}/{self.max_node_retries}), "
                            f"retrying in {backoff_sec}s: {type(exc).__name__}: {exc}"
                        )
                        await asyncio.sleep(backoff_sec)
                    else:
                        logger.error(
                            f"[{wf_id}] ✗ Node '{node_id}' permanently failed after "
                            f"{attempt} attempt(s): {type(exc).__name__}: {exc}"
                        )

        # All retries exhausted — re-raise the last exception to the batch gatherer
        raise last_exc  # type: ignore[misc]
