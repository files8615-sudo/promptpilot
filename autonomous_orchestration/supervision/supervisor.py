"""
SupervisionTree: Hierarchical supervision for autonomous workflow execution.

Owns per-node retry budgets and orchestrates the failure → rollback → escalation
flow for every node in a workflow. Designed to be composed with
:class:`~autonomous_orchestration.engine.executor.AsyncDAGExecutor` but usable
independently for custom execution loops.

Supervision lifecycle per node:

1. **HEALTHY** — node succeeded.
2. **DEGRADED** — node failed but still has retry budget remaining.
3. **FAILED** — retry budget exhausted; triggers :meth:`initiate_rollback`.
4. **ROLLED_BACK** — rollback coroutine ran successfully.
5. **ESCALATED** — rollback itself failed (or was not possible); human escalation
   notification is dispatched via an HTTP webhook.

Erlang/OTP influence:
    This class mirrors the *one-for-one* restart strategy from Erlang OTP supervision
    trees — each node is supervised independently, and a failure in one node does not
    directly affect sibling nodes (siblings still run unless downstream dependency exists).
"""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------

class NodeHealthStatus(Enum):
    """Lifecycle states for a supervised DAG node."""
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    FAILED = "failed"
    ROLLED_BACK = "rolled_back"
    ESCALATED = "escalated"


# ---------------------------------------------------------------------------
# Per-node supervision record
# ---------------------------------------------------------------------------

@dataclass
class NodeSupervision:
    """
    Tracks the supervision state for a single DAG node.

    Attributes:
        node_id:         DAG node identifier.
        max_retries:     Retry budget granted to this node.
        retry_count:     Number of failures observed so far.
        status:          Current :class:`NodeHealthStatus`.
        failures:        Chronological list of stringified error messages.
        last_failure_at: UNIX timestamp of the most recent failure, or None.
    """
    node_id: str
    max_retries: int = 3
    retry_count: int = 0
    status: NodeHealthStatus = NodeHealthStatus.HEALTHY
    failures: List[str] = field(default_factory=list)
    last_failure_at: Optional[float] = None


# ---------------------------------------------------------------------------
# SupervisionTree
# ---------------------------------------------------------------------------

class SupervisionTree:
    """
    Hierarchical supervision manager for all nodes in a workflow execution.

    Usage::

        tree = SupervisionTree(
            workflow_id="wf-abc123",
            escalation_webhook_url="https://ops.example.com/alerts",
            max_retries_per_node=3,
        )
        tree.register_node("document_parse")

        # On failure:
        status = tree.record_failure("document_parse", "Timeout after 30 s")
        if status == NodeHealthStatus.FAILED:
            await tree.initiate_rollback("document_parse", rollback_fn=my_rollback)

        # On success:
        tree.record_success("document_parse")

        # Inspect current state:
        print(tree.get_tree_status())

    Args:
        workflow_id:              Identifier of the owning workflow (for logs/webhooks).
        escalation_webhook_url:   Optional HTTP(S) URL to POST escalation payloads to.
        max_retries_per_node:     Default retry budget for auto-registered nodes.
    """

    def __init__(
        self,
        workflow_id: str,
        escalation_webhook_url: Optional[str] = None,
        max_retries_per_node: int = 3,
    ) -> None:
        self.workflow_id = workflow_id
        self.escalation_webhook_url = escalation_webhook_url
        self.max_retries_per_node = max_retries_per_node
        self._nodes: Dict[str, NodeSupervision] = {}

    # ------------------------------------------------------------------
    # Node lifecycle
    # ------------------------------------------------------------------

    def register_node(self, node_id: str, max_retries: Optional[int] = None) -> None:
        """
        Explicitly register a node for supervision before execution begins.

        Nodes are also auto-registered on first :meth:`record_failure` or
        :meth:`record_success` call if not pre-registered.

        Args:
            node_id:     DAG node identifier.
            max_retries: Per-node retry override; falls back to
                         ``max_retries_per_node`` if omitted.
        """
        retries = max_retries if max_retries is not None else self.max_retries_per_node
        self._nodes[node_id] = NodeSupervision(
            node_id=node_id,
            max_retries=retries,
        )
        logger.debug(
            f"[{self.workflow_id}] SupervisionTree: registered node '{node_id}' "
            f"(max_retries={retries})"
        )

    def record_failure(self, node_id: str, error: str) -> NodeHealthStatus:
        """
        Record a node failure and return the recommended next action.

        Auto-registers the node if it was not pre-registered.

        Args:
            node_id: DAG node that failed.
            error:   Stringified exception / error description.

        Returns:
            :attr:`NodeHealthStatus.DEGRADED`  — retries remaining.
            :attr:`NodeHealthStatus.FAILED`    — retries exhausted, rollback required.
        """
        if node_id not in self._nodes:
            self.register_node(node_id)

        node = self._nodes[node_id]
        node.retry_count += 1
        node.failures.append(error)
        node.last_failure_at = time.time()

        if node.retry_count < node.max_retries:
            node.status = NodeHealthStatus.DEGRADED
            logger.warning(
                f"[{self.workflow_id}] Node '{node_id}' failed "
                f"(attempt {node.retry_count}/{node.max_retries}): {error}"
            )
        else:
            node.status = NodeHealthStatus.FAILED
            logger.error(
                f"[{self.workflow_id}] Node '{node_id}' exhausted all "
                f"{node.max_retries} retry attempt(s). Triggering rollback."
            )

        return node.status

    def record_success(self, node_id: str) -> None:
        """
        Mark a node as successfully completed and reset its health status.

        Auto-registers the node if it was not pre-registered.

        Args:
            node_id: DAG node that completed successfully.
        """
        if node_id not in self._nodes:
            self.register_node(node_id)

        node = self._nodes[node_id]
        node.status = NodeHealthStatus.HEALTHY
        logger.debug(
            f"[{self.workflow_id}] Node '{node_id}' recorded as HEALTHY "
            f"(after {node.retry_count} failure(s))"
        )

    # ------------------------------------------------------------------
    # Rollback & escalation
    # ------------------------------------------------------------------

    async def initiate_rollback(
        self,
        node_id: str,
        rollback_fn: Optional[Callable[[str], Any]] = None,
    ) -> None:
        """
        Initiate rollback for a permanently failed node.

        If a ``rollback_fn`` is provided it is awaited; if it raises, escalation
        is triggered automatically.

        Args:
            node_id:     The node to roll back.
            rollback_fn: Optional async callable ``rollback_fn(node_id) -> Any``.
                         If ``None``, the node is simply marked ``ROLLED_BACK``
                         and a warning is logged.
        """
        logger.warning(
            f"[{self.workflow_id}] Initiating rollback for node '{node_id}'"
        )

        node = self._nodes.get(node_id)
        if node:
            node.status = NodeHealthStatus.ROLLED_BACK

        if rollback_fn is None:
            logger.warning(
                f"[{self.workflow_id}] No rollback function provided for '{node_id}' — "
                "marking as ROLLED_BACK without compensation logic."
            )
            return

        try:
            if asyncio.iscoroutinefunction(rollback_fn):
                await rollback_fn(node_id)
            else:
                # Support sync callables for convenience
                rollback_fn(node_id)
            logger.info(
                f"[{self.workflow_id}] Rollback completed for node '{node_id}'"
            )
        except Exception as exc:
            logger.error(
                f"[{self.workflow_id}] Rollback FAILED for node '{node_id}': "
                f"{type(exc).__name__}: {exc}"
            )
            await self.escalate(
                node_id,
                reason=f"Rollback failed with {type(exc).__name__}: {exc}",
            )

    async def escalate(self, node_id: str, reason: str) -> None:
        """
        Escalate a permanently failed + non-recoverable node to human operators.

        Posts an escalation payload to ``escalation_webhook_url`` if configured.
        Always logs a CRITICAL message regardless of webhook availability.

        Args:
            node_id: The node requiring human intervention.
            reason:  Human-readable description of why escalation was triggered.
        """
        node = self._nodes.get(node_id)
        if node:
            node.status = NodeHealthStatus.ESCALATED

        logger.critical(
            f"[{self.workflow_id}] ⚠️  HUMAN ESCALATION REQUIRED — "
            f"Node: '{node_id}', Reason: {reason}"
        )

        if not self.escalation_webhook_url:
            logger.warning(
                f"[{self.workflow_id}] No escalation_webhook_url configured — "
                "escalation logged only; no external notification sent."
            )
            return

        payload: Dict[str, Any] = {
            "workflow_id": self.workflow_id,
            "node_id": node_id,
            "reason": reason,
            "failures": node.failures if node else [],
            "retry_count": node.retry_count if node else 0,
            "escalated_at": time.time(),
        }

        try:
            import httpx  # optional dependency — install httpx for webhook support
            from services.security.ssrf_protection import SSRFSafeAsyncTransport
            async with httpx.AsyncClient(timeout=10.0, transport=SSRFSafeAsyncTransport()) as client:
                response = await client.post(
                    self.escalation_webhook_url,
                    json=payload,
                    headers={"Content-Type": "application/json"},
                )
                response.raise_for_status()
            logger.info(
                f"[{self.workflow_id}] Escalation webhook delivered to "
                f"{self.escalation_webhook_url} (HTTP {response.status_code})"
            )
        except ImportError:
            logger.error(
                "httpx is not installed. Install it with `pip install httpx` "
                "to enable escalation webhooks."
            )
        except Exception as exc:
            logger.error(
                f"[{self.workflow_id}] Failed to deliver escalation webhook to "
                f"{self.escalation_webhook_url}: {type(exc).__name__}: {exc}"
            )

    # ------------------------------------------------------------------
    # Introspection
    # ------------------------------------------------------------------

    def get_tree_status(self) -> Dict[str, Any]:
        """
        Return a snapshot of the current supervision tree state.

        Suitable for serialisation to JSON for the Command Center status endpoint.

        Returns:
            Dict with keys ``workflow_id`` and ``nodes`` (a dict mapping node_id
            to its supervision record summary).
        """
        return {
            "workflow_id": self.workflow_id,
            "nodes": {
                node_id: {
                    "status": node.status.value,
                    "retry_count": node.retry_count,
                    "max_retries": node.max_retries,
                    "failure_count": len(node.failures),
                    "last_failure_at": node.last_failure_at,
                }
                for node_id, node in self._nodes.items()
            },
        }

    def failed_nodes(self) -> List[str]:
        """Return IDs of all nodes that permanently failed (FAILED or ESCALATED)."""
        return [
            node_id
            for node_id, node in self._nodes.items()
            if node.status in (NodeHealthStatus.FAILED, NodeHealthStatus.ESCALATED)
        ]

    def all_healthy(self) -> bool:
        """Return True if every registered node is in HEALTHY or ROLLED_BACK status."""
        return all(
            node.status in (NodeHealthStatus.HEALTHY, NodeHealthStatus.ROLLED_BACK)
            for node in self._nodes.values()
        )
