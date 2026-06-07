"""
ai_safety.telemetry
=====================
Telemetry, metrics, and audit logging for the AI Safety Engine.

Provides an immutable, structured audit trail of every safety event,
threat detection, and restriction enforced.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

from .threat_models import SafetyVerdict


# Configure a dedicated safety logger
# In production, this would ship to an SIEM (Splunk, Datadog, etc.)
logger = logging.getLogger("ai_safety_audit")
logger.setLevel(logging.INFO)
if not logger.handlers:
    # Use a file handler for local testing/audit
    try:
        log_dir = os.path.join(os.path.dirname(__file__), "..", "logs")
        os.makedirs(log_dir, exist_ok=True)
        handler = logging.FileHandler(os.path.join(log_dir, "safety_audit.jsonl"))
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
    except Exception:
        # Fallback to console if directory creation fails
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("SAFETY_AUDIT: %(message)s"))
        logger.addHandler(handler)


@dataclass
class SafetyAuditRecord:
    request_id:   str
    session_id:   str
    user_id:      str
    stage:        str                  # PRE_FLIGHT | POST_FLIGHT
    verdict:      SafetyVerdict
    risk_score:   int
    threat_count: int
    blocked:      bool
    block_reason: Optional[str] = None
    metadata:     Dict[str, Any] = field(default_factory=dict)
    ts:           float = field(default_factory=time.time)

    def to_json(self) -> str:
        d = asdict(self)
        d["verdict"] = self.verdict.value
        return json.dumps(d)


class SafetyTelemetry:
    """Tracks safety metrics and emits audit logs."""
    
    def __init__(self):
        self._lock = threading.RLock()
        self._stats = {
            "total_pre_flight": 0,
            "total_post_flight": 0,
            "total_blocked": 0,
            "total_sanitized": 0,
            "total_threats_detected": 0,
        }
        
    def log_event(self, record: SafetyAuditRecord) -> None:
        """Record a safety event and update aggregate metrics."""
        # 1. Ship to audit log
        logger.info(record.to_json())
        
        # 2. Update in-memory metrics
        with self._lock:
            if record.stage == "PRE_FLIGHT":
                self._stats["total_pre_flight"] += 1
            else:
                self._stats["total_post_flight"] += 1
                
            if record.blocked:
                self._stats["total_blocked"] += 1
            elif record.verdict == SafetyVerdict.SANITIZED:
                self._stats["total_sanitized"] += 1
                
            self._stats["total_threats_detected"] += record.threat_count

    def global_stats(self) -> Dict[str, Any]:
        """Return current safety system statistics."""
        with self._lock:
            return dict(self._stats)


# Module-level singleton
safety_telemetry = SafetyTelemetry()
