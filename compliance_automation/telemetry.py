"""
compliance_automation.telemetry
===============================
Tamper-Evident Compliance Audit Logger.

Provides an append-only ledger for all compliance-related state changes.
"""
from __future__ import annotations

import json
import time
import logging
import threading
import hashlib
import asyncio
from dataclasses import dataclass
from typing import Dict, List, Any


logger = logging.getLogger("compliance_telemetry")


@dataclass
class AuditEvent:
    id: str
    timestamp: float
    event_type: str
    actor_id: str
    details: Dict[str, Any]
    previous_hash: str
    signature: str  # Hash of (timestamp + event_type + actor + details + previous_hash)


class ComplianceLedger:
    """An in-memory append-only tamper-evident log for compliance events."""

    def __init__(self):
        self._lock = threading.RLock()
        self._chain: List[AuditEvent] = []
        self._last_hash: str = "GENESIS"

    def log_event(self, event_type: str, actor_id: str, details: Dict[str, Any]) -> str:
        """Appends a cryptographically chained event to the ledger."""
        with self._lock:
            ts = time.time()
            event_id = f"AUD-{int(ts*1000)}"
            
            # Create signature
            data_str = json.dumps(details, sort_keys=True)
            raw = f"{ts}|{event_type}|{actor_id}|{data_str}|{self._last_hash}"
            sig = hashlib.sha256(raw.encode("utf-8")).hexdigest()
            
            event = AuditEvent(
                id=event_id, timestamp=ts, event_type=event_type,
                actor_id=actor_id, details=details,
                previous_hash=self._last_hash, signature=sig
            )
            
            self._chain.append(event)
            self._last_hash = sig
            
            logger.info(f"Compliance Audit Logged: {event_type} by {actor_id} (Sig: {sig[:8]}...)")
            return event_id

    def verify_chain(self) -> bool:
        """Validates that the ledger has not been tampered with."""
        with self._lock:
            prev_hash = "GENESIS"
            for event in self._chain:
                data_str = json.dumps(event.details, sort_keys=True)
                raw = f"{event.timestamp}|{event.event_type}|{event.actor_id}|{data_str}|{prev_hash}"
                expected_sig = hashlib.sha256(raw.encode("utf-8")).hexdigest()
                
                if event.signature != expected_sig:
                    logger.error(f"CORRUPTION DETECTED in Audit Event {event.id}")
                    return False
                    
                prev_hash = event.signature
                
            return True


# Module-level singleton
compliance_ledger = ComplianceLedger()


class AuditChainVerifier:
    def __init__(self, interval_seconds: int = 60):
        self.interval_seconds = interval_seconds
        self._running = False
        self._task = None

    async def start(self):
        self._running = True
        self._task = asyncio.create_task(self._loop())
        logger.info("AuditChainVerifier started.")

    async def stop(self):
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("AuditChainVerifier stopped.")

    async def _loop(self):
        while self._running:
            try:
                await asyncio.sleep(self.interval_seconds)
                is_valid = compliance_ledger.verify_chain()
                if not is_valid:
                    try:
                        from sre_operations.incident_response import incident_orchestrator, Severity
                        incident_orchestrator.declare_incident(
                            title="CRITICAL: Compliance Ledger Tampering Detected",
                            description="The cryptographic chain of the compliance ledger is broken.",
                            severity=Severity.SEV1
                        )
                    except Exception as e:
                        logger.error(f"Failed to declare incident: {e}")
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"AuditChainVerifier error: {e}")

audit_chain_verifier = AuditChainVerifier()
