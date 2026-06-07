"""
compliance_automation.evidence_pipeline
=======================================
Audit Evidence Collection and Pipeline.

Automates the background collection of system states (AWS IAM, DB encryption, SLOs)
and generates audit-readiness reports on demand.
"""
from __future__ import annotations

import json
import time
import logging
from dataclasses import dataclass
from typing import Dict, List, Any


logger = logging.getLogger("compliance_evidence")


@dataclass
class EvidenceArtifact:
    id: str
    control_id: str
    timestamp: float
    data: Dict[str, Any]
    signature: str # cryptographic hash of data for tamper evidence


class EvidencePipeline:
    """Collects and stores evidence for audit readiness."""

    def __init__(self):
        self._artifacts: List[EvidenceArtifact] = []

    def collect_evidence(self, control_id: str, data: Dict[str, Any]) -> EvidenceArtifact:
        """Snapshots current system state as evidence."""
        import hashlib
        data_str = json.dumps(data, sort_keys=True)
        sig = hashlib.sha256(data_str.encode("utf-8")).hexdigest()
        
        artifact = EvidenceArtifact(
            id=f"EV-{int(time.time())}",
            control_id=control_id,
            timestamp=time.time(),
            data=data,
            signature=sig
        )
        self._artifacts.append(artifact)
        logger.info(f"Evidence {artifact.id} collected for control {control_id}")
        
        # Integrate with ControlMatrix to update evaluation timestamp
        from .control_mapping import control_matrix, ControlStatus
        
        # Basic heuristic: if data contains "error", mark degraded
        status = ControlStatus.EFFECTIVE
        if "error" in str(data).lower() or data.get("is_compliant") is False:
            status = ControlStatus.DEGRADED
            
        control_matrix.update_control_status(control_id, status, time.time())
        return artifact

    def generate_audit_report(self) -> Dict[str, Any]:
        """Compiles an audit-ready JSON report of all controls and latest evidence."""
        from .control_mapping import control_matrix
        
        report = {
            "generated_at": time.time(),
            "controls": {},
            "evidence_count": len(self._artifacts)
        }
        
        for c_id, ctrl in control_matrix._internal_controls.items():
            ctrl_evidence = [a for a in self._artifacts if a.control_id == c_id]
            latest_ev = ctrl_evidence[-1] if ctrl_evidence else None
            
            report["controls"][c_id] = {
                "name": ctrl.name,
                "status": ctrl.status.value,
                "last_evaluated": ctrl.last_evaluated_at,
                "latest_evidence_id": latest_ev.id if latest_ev else None
            }
            
        return report


# Module-level singleton
evidence_pipeline = EvidencePipeline()
