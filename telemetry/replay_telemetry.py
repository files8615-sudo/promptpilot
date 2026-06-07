"""
telemetry/replay_telemetry.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Replay-aware telemetry reconstruction from WAL events.

Given a workflow_id and its WAL sequence, reconstructs the exact
telemetry timeline of a past execution by synthesizing OpenTelemetry spans
from WAL events. Enables forensic debugging without requiring live traces
to be retained in Tempo beyond their retention window.

The reconstructed spans are tagged with `replay.synthetic=true` so they
are clearly distinguished from live traces in Grafana.
"""
from __future__ import annotations

import json
import logging
import os
import time
import uuid
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_WAL_DIR = os.getenv("WAL_DIR", "/tmp/execution_wal")


class ReplayTelemetryReconstructor:
    """
    Reconstructs OTel trace timelines from WAL event logs.

    Usage::

        reconstructor = ReplayTelemetryReconstructor()
        spans = reconstructor.reconstruct_from_wal("wf-123")
        await reconstructor.emit_to_collector(spans, collector_endpoint="http://localhost:4318")
    """

    def reconstruct_from_wal(self, workflow_id: str) -> List[Dict[str, Any]]:
        """
        Build a list of synthetic OTel span dicts from a workflow's WAL.

        Each WAL event pair (node_started, node_completed/node_failed)
        becomes one synthetic span with accurate timing.

        Returns list of OTLP-compatible span dicts.
        """
        try:
            from services.replay.wal_reader import WALReader
            reader = WALReader()
            events = list(reader.replay_workflow(workflow_id))
        except Exception as exc:
            logger.error(f"ReplayTelemetry: Failed to read WAL for {workflow_id}: {exc}")
            return []

        if not events:
            logger.warning(f"ReplayTelemetry: No WAL events found for {workflow_id}")
            return []

        # Build trace_id from workflow_id (deterministic, for correlation)
        import hashlib
        trace_id = hashlib.md5(workflow_id.encode()).hexdigest().ljust(32, "0")[:32]
        root_span_id = uuid.uuid4().hex[:16]

        spans = []
        node_starts: Dict[str, Dict] = {}

        # Workflow root span
        first_ts = events[0].get("written_at", time.time())
        last_ts = events[-1].get("written_at", first_ts)
        root_span = self._build_span(
            trace_id=trace_id,
            span_id=root_span_id,
            parent_span_id=None,
            operation_name=f"workflow.{workflow_id}",
            start_time_unix_ms=first_ts * 1000,
            end_time_unix_ms=last_ts * 1000,
            attributes={
                "workflow.id": workflow_id,
                "replay.synthetic": True,
                "replay.source": "wal",
                "span.type": "workflow_root",
            },
            status="OK",
        )
        spans.append(root_span)

        for event in events:
            node_id = event.get("node_id", "unknown")
            event_type = event.get("event_type", "")
            ts = event.get("written_at", time.time())

            if event_type == "node_started":
                node_starts[node_id] = event

            elif event_type in ("node_completed", "node_failed"):
                start_event = node_starts.pop(node_id, None)
                start_ts = start_event.get("written_at", ts) if start_event else ts
                duration_ms = (ts - start_ts) * 1000

                span = self._build_span(
                    trace_id=trace_id,
                    span_id=uuid.uuid4().hex[:16],
                    parent_span_id=root_span_id,
                    operation_name=f"dag.node.{node_id}",
                    start_time_unix_ms=start_ts * 1000,
                    end_time_unix_ms=ts * 1000,
                    attributes={
                        "workflow.id": workflow_id,
                        "dag.node.id": node_id,
                        "dag.node.duration_ms": round(duration_ms, 2),
                        "dag.node.status": event_type,
                        "replay.synthetic": True,
                        "replay.source": "wal",
                        "replay.original_seq": event.get("sequence", 0),
                    },
                    status="OK" if event_type == "node_completed" else "ERROR",
                    error_message=event.get("payload", {}).get("error") if event_type == "node_failed" else None,
                )
                spans.append(span)

        logger.info(f"ReplayTelemetry: Reconstructed {len(spans)} spans for {workflow_id}")
        return spans

    @staticmethod
    def _build_span(
        trace_id: str,
        span_id: str,
        parent_span_id: Optional[str],
        operation_name: str,
        start_time_unix_ms: float,
        end_time_unix_ms: float,
        attributes: Dict[str, Any],
        status: str = "OK",
        error_message: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Build an OTLP-compatible span dict."""
        span = {
            "traceId": trace_id,
            "spanId": span_id,
            "parentSpanId": parent_span_id,
            "name": operation_name,
            "kind": 1,  # INTERNAL
            "startTimeUnixNano": int(start_time_unix_ms * 1_000_000),
            "endTimeUnixNano": int(end_time_unix_ms * 1_000_000),
            "attributes": [
                {"key": k, "value": {"stringValue": str(v)}}
                for k, v in attributes.items()
            ],
            "status": {"code": 1 if status == "OK" else 2},
        }
        if error_message:
            span["events"] = [{
                "name": "exception",
                "timeUnixNano": int(end_time_unix_ms * 1_000_000),
                "attributes": [
                    {"key": "exception.message", "value": {"stringValue": error_message}}
                ],
            }]
        return span

    async def emit_to_collector(
        self,
        spans: List[Dict[str, Any]],
        collector_endpoint: Optional[str] = None,
    ) -> bool:
        """
        POST reconstructed spans to an OTLP HTTP endpoint.
        Used by the forensic debugger to push WAL-reconstructed traces into Tempo.
        """
        if not spans:
            return False
        endpoint = collector_endpoint or os.getenv(
            "OTEL_COLLECTOR_HTTP_ENDPOINT", "http://localhost:4318"
        )
        url = f"{endpoint}/v1/traces"
        payload = {
            "resourceSpans": [{
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "ai-runtime-replay"}},
                        {"key": "replay.synthetic", "value": {"boolValue": True}},
                    ]
                },
                "scopeSpans": [{"spans": spans}],
            }]
        }
        try:
            import aiohttp
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    url,
                    json=payload,
                    headers={"Content-Type": "application/json"},
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as resp:
                    if resp.status < 300:
                        logger.info(f"ReplayTelemetry: Emitted {len(spans)} spans to {url}")
                        return True
                    else:
                        logger.warning(f"ReplayTelemetry: Collector returned {resp.status}")
                        return False
        except ImportError:
            logger.warning("aiohttp not installed — cannot emit replay spans to collector")
            return False
        except Exception as exc:
            logger.error(f"ReplayTelemetry: Emit failed: {exc}")
            return False
