"""
telemetry/causal_lineage.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━
Causal execution lineage graph builder.

Constructs directed acyclic graphs (DAGs) from OTel span parent-child
relationships, making it possible to answer:
  - "What was the causal sequence of operations for workflow W?"
  - "Which upstream service caused this downstream failure?"
  - "What was the exact execution order including parallel branches?"

Lineage graphs are stored in Redis as adjacency lists with TTL=24h.
Key: ``lineage:{trace_id}`` → JSON-serialized CausalGraph
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_LINEAGE_TTL_SEC = 86400  # 24 hours
_LINEAGE_KEY_PREFIX = "lineage:"


@dataclass
class SpanNode:
    """A single span in the causal execution graph."""
    span_id: str
    parent_span_id: Optional[str]
    operation_name: str
    service_name: str
    tenant_id: str
    start_time_unix_ns: int
    duration_ms: float
    status: str           # "OK" | "ERROR" | "UNSET"
    attributes: Dict[str, Any] = field(default_factory=dict)
    children: List[str] = field(default_factory=list)  # child span_ids


@dataclass
class CausalGraph:
    """Complete causal execution graph for one trace."""
    trace_id: str
    root_span_id: Optional[str]
    nodes: Dict[str, SpanNode]           # span_id → SpanNode
    total_duration_ms: float
    critical_path: List[str]             # span_ids on the critical (slowest) path
    recorded_at: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "root_span_id": self.root_span_id,
            "nodes": {k: asdict(v) for k, v in self.nodes.items()},
            "total_duration_ms": self.total_duration_ms,
            "critical_path": self.critical_path,
            "recorded_at": self.recorded_at,
        }

    @classmethod
    def from_dict(cls, d: Dict) -> "CausalGraph":
        nodes = {
            k: SpanNode(**v) for k, v in d.get("nodes", {}).items()
        }
        return cls(
            trace_id=d["trace_id"],
            root_span_id=d.get("root_span_id"),
            nodes=nodes,
            total_duration_ms=d.get("total_duration_ms", 0.0),
            critical_path=d.get("critical_path", []),
            recorded_at=d.get("recorded_at", 0.0),
        )


class CausalLineageBuilder:
    """
    Builds and persists causal execution lineage graphs.

    Usage::

        builder = CausalLineageBuilder(redis_client)
        builder.record_span(span_id="s1", parent_span_id=None, ...)
        builder.record_span(span_id="s2", parent_span_id="s1", ...)
        graph = builder.finalize_graph("trace-abc")
        await builder.persist(graph)
    """

    def __init__(self, redis_client=None):
        self._redis = redis_client
        # In-memory buffer: trace_id → {span_id → SpanNode}
        self._buffer: Dict[str, Dict[str, SpanNode]] = {}

    def record_span(
        self,
        trace_id: str,
        span_id: str,
        operation_name: str,
        service_name: str = "unknown",
        parent_span_id: Optional[str] = None,
        tenant_id: str = "unknown",
        start_time_unix_ns: int = 0,
        duration_ms: float = 0.0,
        status: str = "OK",
        attributes: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Record a span into the in-memory lineage buffer."""
        if trace_id not in self._buffer:
            self._buffer[trace_id] = {}

        node = SpanNode(
            span_id=span_id,
            parent_span_id=parent_span_id,
            operation_name=operation_name,
            service_name=service_name,
            tenant_id=tenant_id,
            start_time_unix_ns=start_time_unix_ns,
            duration_ms=duration_ms,
            status=status,
            attributes=attributes or {},
        )
        self._buffer[trace_id][span_id] = node

        # Wire parent → child relationship
        if parent_span_id and parent_span_id in self._buffer[trace_id]:
            parent = self._buffer[trace_id][parent_span_id]
            if span_id not in parent.children:
                parent.children.append(span_id)

    def finalize_graph(self, trace_id: str) -> Optional[CausalGraph]:
        """
        Build the final CausalGraph for a trace.
        Computes the critical path (deepest branch by total latency).
        """
        nodes = self._buffer.get(trace_id, {})
        if not nodes:
            return None

        # Find root: span with no parent (or parent not in graph)
        root_id = None
        for span_id, node in nodes.items():
            if node.parent_span_id is None or node.parent_span_id not in nodes:
                root_id = span_id
                break

        # Compute critical path via DFS on latency
        critical_path = _compute_critical_path(nodes, root_id) if root_id else []

        # Total duration = max end time - min start time
        start_ns = min(n.start_time_unix_ns for n in nodes.values() if n.start_time_unix_ns)
        end_ns = max(
            (n.start_time_unix_ns + int(n.duration_ms * 1_000_000))
            for n in nodes.values()
            if n.start_time_unix_ns
        )
        total_ms = (end_ns - start_ns) / 1_000_000 if start_ns and end_ns else 0.0

        graph = CausalGraph(
            trace_id=trace_id,
            root_span_id=root_id,
            nodes=nodes,
            total_duration_ms=total_ms,
            critical_path=critical_path,
        )
        # Clear buffer for this trace
        self._buffer.pop(trace_id, None)
        return graph

    async def persist(self, graph: CausalGraph) -> bool:
        """Persist the CausalGraph to Redis with TTL=24h."""
        if self._redis is None:
            return False
        try:
            key = f"{_LINEAGE_KEY_PREFIX}{graph.trace_id}"
            payload = json.dumps(graph.to_dict(), default=str)
            await self._redis.setex(key, _LINEAGE_TTL_SEC, payload)
            return True
        except Exception as exc:
            logger.error(f"CausalLineageBuilder.persist failed: {exc}")
            return False

    async def get_causal_chain(self, trace_id: str) -> Optional[CausalGraph]:
        """
        Retrieve a previously persisted causal graph.
        Returns None if not found or expired.
        """
        if self._redis is None:
            return None
        try:
            key = f"{_LINEAGE_KEY_PREFIX}{trace_id}"
            raw = await self._redis.get(key)
            if raw is None:
                return None
            return CausalGraph.from_dict(json.loads(raw))
        except Exception as exc:
            logger.error(f"CausalLineageBuilder.get_causal_chain failed: {exc}")
            return None


def _compute_critical_path(
    nodes: Dict[str, SpanNode], root_id: Optional[str]
) -> List[str]:
    """
    DFS to find the critical path (maximum cumulative latency path from root).
    Returns ordered list of span_ids on the critical path.
    """
    if not root_id or root_id not in nodes:
        return []

    def dfs(span_id: str) -> Tuple[float, List[str]]:
        node = nodes[span_id]
        if not node.children:
            return node.duration_ms, [span_id]

        best_latency = -1.0
        best_path: List[str] = []
        for child_id in node.children:
            if child_id in nodes:
                child_latency, child_path = dfs(child_id)
                if child_latency > best_latency:
                    best_latency = child_latency
                    best_path = child_path

        total = node.duration_ms + (best_latency if best_latency >= 0 else 0)
        return total, [span_id] + best_path

    _, path = dfs(root_id)
    return path
