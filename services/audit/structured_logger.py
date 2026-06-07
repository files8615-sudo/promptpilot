"""
Structured Audit Logger — SOC2-Ready

Emits financial, security, API, and error events as JSON log lines.
Designed for SIEM ingestion (Datadog, Splunk, Cloud Logging).

This module lives in services/audit/ to avoid shadowing services/observability.py.

Import:
  from services.audit.structured_logger import audit_log, get_audit_logger

Required fields on every audit event:
  event_type, user_id, org_id, request_id, severity, timestamp, region, service

Financial events additionally:  amount, currency, provider, ledger_entry_id
Security events additionally:   ip_address (GDPR-masked), action, reason
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, Optional

_REGION  = os.getenv("REGION", "us-central1")
_SERVICE = os.getenv("SERVICE_NAME", "ai-saas-api")

logger = logging.getLogger("audit")

if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False


def _mask_ip(ip: str) -> str:
    """Zero last octet: 192.168.1.42 → 192.168.1.0 (GDPR pseudonymization)."""
    if not ip:
        return ""
    parts = ip.split(".")
    if len(parts) == 4:
        parts[-1] = "0"
        return ".".join(parts)
    return ":".join(ip.split(":")[:4]) + "::/64"


def _decimal_str(v) -> str:
    if isinstance(v, Decimal):
        return str(v)
    return str(v) if v is not None else ""


class AuditLogger:
    """SOC2-ready structured audit logger."""

    def _base(self, event_type, user_id, severity="INFO", request_id="", org_id=None):
        return {
            "timestamp":  datetime.now(timezone.utc).isoformat(),
            "event_type": event_type,
            "user_id":    user_id,
            "org_id":     org_id,
            "request_id": request_id,
            "severity":   severity,
            "service":    _SERVICE,
            "region":     _REGION,
        }

    def financial(self, event_type, *, user_id, amount, currency,
                  provider="", ledger_entry_id="", plan_code="",
                  request_id="", org_id=None, extra=None) -> None:
        payload = self._base(event_type, user_id, "INFO", request_id, org_id)
        payload.update({
            "amount": _decimal_str(amount), "currency": currency,
            "provider": provider, "ledger_entry_id": ledger_entry_id,
            "plan_code": plan_code,
        })
        if extra:
            payload.update(extra)
        logger.info(json.dumps(payload, default=str))

    def security(self, event_type, *, user_id, action, ip_address="",
                 reason="", request_id="", org_id=None, severity="WARN", extra=None) -> None:
        payload = self._base(event_type, user_id, severity, request_id, org_id)
        payload.update({
            "action": action, "ip_address": _mask_ip(ip_address), "reason": reason,
        })
        if extra:
            payload.update(extra)
        logger.warning(json.dumps(payload, default=str))

    def api(self, event_type, *, user_id, method, path, status_code,
            latency_ms, request_id="", org_id=None) -> None:
        sev = "INFO" if status_code < 400 else "WARN" if status_code < 500 else "ERROR"
        payload = self._base(event_type, user_id, sev, request_id, org_id)
        payload.update({
            "method": method, "path": path,
            "status_code": status_code, "latency_ms": round(latency_ms, 2),
        })
        logger.info(json.dumps(payload, default=str))

    def error(self, event_type, *, user_id="", error, stack_trace="",
              request_id="", org_id=None, extra=None) -> None:
        payload = self._base(event_type, user_id, "ERROR", request_id, org_id)
        payload.update({"error": error, "stack_trace": stack_trace[:500]})
        if extra:
            payload.update(extra)
        logger.error(json.dumps(payload, default=str))

    def critical(self, event_type, *, user_id="", details="",
                 request_id="", pagerduty_trigger=False, extra=None) -> None:
        payload = self._base(event_type, user_id, "CRITICAL", request_id)
        payload.update({"details": details, "pagerduty_trigger": pagerduty_trigger})
        if extra:
            payload.update(extra)
        logger.critical(json.dumps(payload, default=str))
        if pagerduty_trigger:
            try:
                from prometheus_client import Counter
                Counter("pagerduty_trigger_total", "Critical PD triggers", ["event_type"])\
                    .labels(event_type=event_type).inc()
            except Exception:
                pass


audit_log = AuditLogger()


def get_audit_logger() -> AuditLogger:
    return audit_log
