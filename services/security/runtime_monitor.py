"""
Runtime Security Monitor — eBPF + Falco + Tetragon Integration
SIEM event pipeline for the AI SaaS platform.

Architecture:
  Falco/Tetragon → Falco Sidekick → Kafka/Redis Streams → SIEM Aggregator
  eBPF syscall telemetry → Prometheus → Grafana

This module:
  1. Consumes Falco alerts via HTTP webhook (Falco Sidekick target)
  2. Consumes Tetragon TracingPolicy events via gRPC
  3. Enriches events with K8s metadata
  4. Deduplicates + rate-limits alert storms
  5. Emits to SIEM (Elastic/Splunk) and Prometheus
  6. Pages PagerDuty on CRITICAL severity
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/security", tags=["security"])

# ── Configuration ──────────────────────────────────────────────────────────
FALCO_WEBHOOK_SECRET   = os.getenv("FALCO_WEBHOOK_SECRET", "")
PAGERDUTY_ROUTING_KEY  = os.getenv("PAGERDUTY_ROUTING_KEY", "")
SIEM_ENDPOINT          = os.getenv("SIEM_ENDPOINT", "")      # Elastic/Splunk HEC
SIEM_TOKEN             = os.getenv("SIEM_TOKEN", "")
DEDUP_WINDOW_S         = int(os.getenv("ALERT_DEDUP_WINDOW_S", "60"))
RATE_LIMIT_PER_MIN     = int(os.getenv("ALERT_RATE_LIMIT_PER_MIN", "20"))

# In-memory dedup cache (Redis preferred in prod)
_dedup_cache: Dict[str, float] = {}
_rate_counters: Dict[str, List[float]] = {}


class Severity(str, Enum):
    CRITICAL = "CRITICAL"
    HIGH     = "HIGH"
    MEDIUM   = "MEDIUM"
    LOW      = "LOW"
    INFO     = "INFO"


@dataclass
class SecurityEvent:
    event_id:     str
    source:       str            # falco | tetragon | ebpf | k8s_audit
    severity:     str
    rule:         str
    message:      str
    container:    Optional[str]
    pod:          Optional[str]
    namespace:    Optional[str]
    node:         Optional[str]
    process:      Optional[str]
    user:         Optional[str]
    timestamp:    str            # ISO8601
    raw:          Dict[str, Any]
    dedup_key:    str


# ── Falco alert receiver ───────────────────────────────────────────────────

@router.post("/falco/webhook")
async def receive_falco_alert(
    request: Request,
    x_falco_token: Optional[str] = Header(None),
) -> JSONResponse:
    """Receive Falco alerts from Falco Sidekick."""
    # Verify webhook secret
    if FALCO_WEBHOOK_SECRET:
        import hmac as _hmac
        import hashlib as _hl
        body = await request.body()
        expected = _hmac.new(
            FALCO_WEBHOOK_SECRET.encode(), body, _hl.sha256
        ).hexdigest()
        if not _hmac.compare_digest(expected, x_falco_token or ""):
            raise HTTPException(401, "Invalid Falco webhook signature")
    else:
        body = await request.body()

    try:
        payload = json.loads(body)
    except Exception:
        raise HTTPException(400, "Invalid JSON payload")

    event = _parse_falco_event(payload)
    await _process_event(event)
    return JSONResponse({"status": "processed", "event_id": event.event_id})


def _parse_falco_event(payload: Dict) -> SecurityEvent:
    """Parse Falco alert JSON into SecurityEvent."""
    output_fields = payload.get("output_fields", {})
    priority = payload.get("priority", "NOTICE").upper()
    severity = _map_falco_priority(priority)

    dedup_key = hashlib.sha256(
        f"{payload.get('rule','')}{output_fields.get('container.name','')}{output_fields.get('proc.name','')}".encode()
    ).hexdigest()[:16]

    return SecurityEvent(
        event_id=f"falco-{int(time.time()*1000)}-{dedup_key}",
        source="falco",
        severity=severity,
        rule=payload.get("rule", "unknown"),
        message=payload.get("output", ""),
        container=output_fields.get("container.name"),
        pod=output_fields.get("k8s.pod.name"),
        namespace=output_fields.get("k8s.ns.name"),
        node=output_fields.get("k8s.node.name"),
        process=output_fields.get("proc.name"),
        user=output_fields.get("user.name"),
        timestamp=payload.get("time", datetime.now(timezone.utc).isoformat()),
        raw=payload,
        dedup_key=dedup_key,
    )


def _map_falco_priority(priority: str) -> str:
    return {
        "EMERGENCY": Severity.CRITICAL,
        "ALERT":     Severity.CRITICAL,
        "CRITICAL":  Severity.CRITICAL,
        "ERROR":     Severity.HIGH,
        "WARNING":   Severity.MEDIUM,
        "NOTICE":    Severity.LOW,
        "INFO":      Severity.INFO,
        "DEBUG":     Severity.INFO,
    }.get(priority, Severity.MEDIUM)


# ── Event processing pipeline ─────────────────────────────────────────────

async def _process_event(event: SecurityEvent) -> None:
    """Full event processing pipeline: dedup → enrich → emit → alert."""

    # 1. Deduplication
    if _is_duplicate(event):
        logger.debug("security_event.dedup rule=%s", event.rule)
        return

    # 2. Rate limiting per rule
    if _is_rate_limited(event.rule):
        logger.warning("security_event.rate_limited rule=%s", event.rule)
        return

    # 3. Log structured event
    logger.info(
        "security_event source=%s severity=%s rule=%s container=%s pod=%s",
        event.source, event.severity, event.rule, event.container, event.pod,
    )
    _emit_prometheus(event)

    # 4. Emit to SIEM
    await _emit_siem(event)

    # 5. PagerDuty for CRITICAL/HIGH
    if event.severity in (Severity.CRITICAL, Severity.HIGH):
        await _page_pagerduty(event)

    # 6. Push to Redis Streams for downstream consumers
    await _push_redis_stream(event)


def _is_duplicate(event: SecurityEvent) -> bool:
    now = time.monotonic()
    key = event.dedup_key
    last_seen = _dedup_cache.get(key, 0)
    if now - last_seen < DEDUP_WINDOW_S:
        return True
    _dedup_cache[key] = now
    # Cleanup old entries
    expired = [k for k, t in _dedup_cache.items() if now - t > DEDUP_WINDOW_S * 2]
    for k in expired:
        _dedup_cache.pop(k, None)
    return False


def _is_rate_limited(rule: str) -> bool:
    now = time.monotonic()
    window = _rate_counters.setdefault(rule, [])
    # Remove events older than 60s
    _rate_counters[rule] = [t for t in window if now - t < 60]
    if len(_rate_counters[rule]) >= RATE_LIMIT_PER_MIN:
        return True
    _rate_counters[rule].append(now)
    return False


def _emit_prometheus(event: SecurityEvent) -> None:
    try:
        from services.observability import get_or_create_counter
        get_or_create_counter(
            "security_events_total",
            "Security events by severity and rule",
            ["source", "severity", "rule"],
        ).labels(
            source=event.source,
            severity=event.severity,
            rule=event.rule[:60],   # truncate long rule names
        ).inc()
    except Exception:
        pass


async def _emit_siem(event: SecurityEvent) -> None:
    """Send event to Elastic SIEM / Splunk HEC."""
    if not SIEM_ENDPOINT or not SIEM_TOKEN:
        return
    try:
        import httpx
        payload = {
            "time":  time.time(),
            "host":  event.node or "unknown",
            "source": "ai-saas-security",
            "sourcetype": f"falco:{event.source}",
            "event": asdict(event),
        }
        from services.security.ssrf_protection import SSRFSafeAsyncTransport
        async with httpx.AsyncClient(timeout=5.0, transport=SSRFSafeAsyncTransport()) as client:
            resp = await client.post(
                SIEM_ENDPOINT,
                json=payload,
                headers={"Authorization": f"Splunk {SIEM_TOKEN}"},
            )
            if resp.status_code >= 400:
                logger.warning("siem.emit_failed status=%d", resp.status_code)
    except Exception as e:
        logger.error("siem.emit_error: %s", e)


async def _page_pagerduty(event: SecurityEvent) -> None:
    """Page PagerDuty on CRITICAL/HIGH severity events."""
    if not PAGERDUTY_ROUTING_KEY:
        return
    try:
        import httpx
        severity_map = {Severity.CRITICAL: "critical", Severity.HIGH: "error"}
        payload = {
            "routing_key": PAGERDUTY_ROUTING_KEY,
            "event_action": "trigger",
            "dedup_key": event.dedup_key,
            "payload": {
                "summary":   f"[{event.severity}] {event.rule}: {event.message[:200]}",
                "severity":  severity_map.get(event.severity, "warning"),
                "source":    event.node or "k8s",
                "timestamp": event.timestamp,
                "custom_details": {
                    "container":  event.container,
                    "pod":        event.pod,
                    "namespace":  event.namespace,
                    "process":    event.process,
                    "rule":       event.rule,
                    "event_id":   event.event_id,
                },
            },
        }
        from services.security.ssrf_protection import SSRFSafeAsyncTransport
        async with httpx.AsyncClient(timeout=10.0, transport=SSRFSafeAsyncTransport()) as client:
            resp = await client.post(
                "https://events.pagerduty.com/v2/enqueue",
                json=payload,
            )
            if resp.status_code == 202:
                logger.info("pagerduty.paged event_id=%s", event.event_id)
            else:
                logger.warning("pagerduty.failed status=%d body=%s",
                               resp.status_code, resp.text[:100])
    except Exception as e:
        logger.error("pagerduty.error: %s", e)


async def _push_redis_stream(event: SecurityEvent) -> None:
    """Push to Redis Streams for downstream SIEM / ML correlation."""
    try:
        from services.redis_client_wrapper import get_redis
        r = await get_redis()
        await r.xadd(
            "security:events",
            {
                "event_id":  event.event_id,
                "source":    event.source,
                "severity":  event.severity,
                "rule":      event.rule,
                "namespace": event.namespace or "",
                "container": event.container or "",
                "timestamp": event.timestamp,
            },
            maxlen=10000,  # keep last 10k events
        )
    except Exception as e:
        logger.debug("redis_stream.push_failed: %s", e)


# ── Tetragon gRPC event receiver ──────────────────────────────────────────

class TetragonEventReceiver:
    """
    Subscribes to Tetragon GetEvents gRPC stream for eBPF kernel-level events.
    Runs as a background asyncio task.
    """

    async def run(self) -> None:
        """Connect to Tetragon gRPC and process events."""
        try:
            import grpc
            from tetragon.api.v1 import tetragon_pb2, tetragon_pb2_grpc
        except ImportError:
            logger.warning("Tetragon gRPC client not installed — skipping eBPF monitoring")
            return

        tetragon_addr = os.getenv("TETRAGON_ADDR", "localhost:54321")
        logger.info("tetragon.connecting addr=%s", tetragon_addr)

        while True:
            try:
                async with grpc.aio.insecure_channel(tetragon_addr) as channel:
                    stub = tetragon_pb2_grpc.FineGuidanceSensorsStub(channel)
                    request = tetragon_pb2.GetEventsRequest(
                        allow_list=[
                            tetragon_pb2.Filter(
                                event_set=[
                                    tetragon_pb2.PROCESS_EXEC,
                                    tetragon_pb2.PROCESS_KPROBE,
                                    tetragon_pb2.PROCESS_TRACEPOINT,
                                    tetragon_pb2.PROCESS_SYSCALL,
                                ]
                            )
                        ]
                    )
                    async for response in stub.GetEvents(request):
                        await self._handle_tetragon_event(response)
            except Exception as e:
                logger.error("tetragon.stream_error: %s — reconnecting in 5s", e)
                await asyncio.sleep(5)

    async def _handle_tetragon_event(self, response) -> None:
        """Convert Tetragon event to SecurityEvent and process."""
        try:
            if response.HasField("process_exec"):
                ev = response.process_exec
                event = SecurityEvent(
                    event_id=f"tetragon-{int(time.time()*1000)}",
                    source="tetragon",
                    severity=self._classify_exec_severity(ev),
                    rule=f"tetragon.process_exec:{ev.process.binary}",
                    message=f"Process executed: {ev.process.binary} {ev.process.arguments}",
                    container=ev.process.pod.container.name if ev.process.HasField("pod") else None,
                    pod=ev.process.pod.name if ev.process.HasField("pod") else None,
                    namespace=ev.process.pod.namespace if ev.process.HasField("pod") else None,
                    node=ev.process.pod.pod_labels.get("kubernetes.io/hostname") if ev.process.HasField("pod") else None,
                    process=ev.process.binary,
                    user=str(ev.process.uid),
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    raw={},
                    dedup_key=hashlib.sha256(f"{ev.process.binary}{ev.process.uid}".encode()).hexdigest()[:16],
                )
                await _process_event(event)
        except Exception as e:
            logger.debug("tetragon.parse_error: %s", e)

    @staticmethod
    def _classify_exec_severity(ev) -> str:
        binary = getattr(ev.process, "binary", "")
        suspicious = {"bash", "sh", "nc", "ncat", "python", "curl", "wget", "chmod"}
        if any(s in binary for s in suspicious):
            return Severity.HIGH
        return Severity.LOW


# ── Alerting Prometheus rules (embedded for reference) ────────────────────

PROMETHEUS_ALERTING_RULES = """
groups:
  - name: security.falco
    interval: 30s
    rules:
      - alert: FalcoCriticalAlert
        expr: rate(security_events_total{severity="CRITICAL"}[5m]) > 0
        for: 0m
        labels:
          severity: critical
          team: security
        annotations:
          summary: "Critical Falco security alert in {{ $labels.namespace }}"
          description: "Rule: {{ $labels.rule }}. Immediate investigation required."

      - alert: FalcoHighAlertStorm
        expr: rate(security_events_total{severity="HIGH"}[5m]) > 0.1
        for: 2m
        labels:
          severity: high
          team: security
        annotations:
          summary: "High-severity security event storm detected"
          description: "{{ $value }} HIGH events/sec for rule {{ $labels.rule }}"

      - alert: FalcoAgentDown
        expr: absent(up{job="falco"}) == 1
        for: 5m
        labels:
          severity: critical
          team: security
        annotations:
          summary: "Falco agent is down — runtime security monitoring gap"

      - alert: CryptoMiningDetected
        expr: security_events_total{rule=~".*[Cc]rypto.*"} > 0
        for: 0m
        labels:
          severity: critical
          team: security
        annotations:
          summary: "Crypto mining activity detected in {{ $labels.container }}"

      - alert: PrivilegeEscalationAttempt
        expr: security_events_total{rule=~".*[Pp]rivilege.*"} > 0
        for: 0m
        labels:
          severity: high
          team: security
        annotations:
          summary: "Privilege escalation attempt in {{ $labels.namespace }}"
"""
