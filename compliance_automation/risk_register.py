"""
compliance_automation.risk_register
===================================
Enterprise Risk Register and DPIA Workflows.

Tracks identified risks, inherent vs. residual scores, and Data Protection
Impact Assessments for new features.
"""
from __future__ import annotations

import time
import logging
import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional


logger = logging.getLogger("compliance_risk")


class RiskLevel(str, Enum):
    LOW      = "low"
    MEDIUM   = "medium"
    HIGH     = "high"
    CRITICAL = "critical"


class RiskStatus(str, Enum):
    OPEN       = "open"
    MITIGATED  = "mitigated"
    ACCEPTED   = "accepted"
    CLOSED     = "closed"


@dataclass
class RiskEntry:
    id: str
    title: str
    description: str
    inherent_risk: RiskLevel
    residual_risk: RiskLevel
    status: RiskStatus
    owner_id: str
    mitigation_plan: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)


class DPIAStatus(str, Enum):
    PENDING_REVIEW  = "pending_review"
    APPROVED        = "approved"
    REJECTED        = "rejected"


@dataclass
class DPIARecord:
    id: str
    feature_name: str
    data_types_processed: List[str]
    processing_purpose: str
    status: DPIAStatus
    reviewer_id: Optional[str] = None
    created_at: float = field(default_factory=time.time)


class RiskRegister:
    """Central tracker for enterprise risks and DPIAs."""

    def __init__(self):
        self._lock = threading.RLock()
        self._risks: Dict[str, RiskEntry] = {}
        self._dpias: Dict[str, DPIARecord] = {}

    def log_risk(self, title: str, description: str, inherent: RiskLevel, owner_id: str) -> str:
        risk_id = f"RSK-{int(time.time())}"
        with self._lock:
            if isinstance(inherent, str):
                inherent = RiskLevel(inherent)
            self._risks[risk_id] = RiskEntry(
                id=risk_id, title=title, description=description,
                inherent_risk=inherent, residual_risk=inherent,
                status=RiskStatus.OPEN, owner_id=owner_id
            )
            logger.warning(f"New Risk Logged: {risk_id} [{inherent.value}] - {title}")
        return risk_id

    def update_risk_mitigation(self, risk_id: str, plan: str, new_residual: RiskLevel) -> None:
        with self._lock:
            if risk_id in self._risks:
                risk = self._risks[risk_id]
                risk.mitigation_plan = plan
                risk.residual_risk = new_residual
                risk.status = RiskStatus.MITIGATED
                risk.updated_at = time.time()
                logger.info(f"Risk {risk_id} mitigated to {new_residual.value}")

    def submit_dpia(self, feature: str, data_types: List[str], purpose: str) -> str:
        """Submit a Data Protection Impact Assessment for a new feature."""
        dpia_id = f"DPIA-{int(time.time()*100)}"
        with self._lock:
            self._dpias[dpia_id] = DPIARecord(
                id=dpia_id, feature_name=feature, 
                data_types_processed=data_types, processing_purpose=purpose,
                status=DPIAStatus.PENDING_REVIEW
            )
            logger.info(f"DPIA submitted for {feature}. ID: {dpia_id}")
        return dpia_id

    def review_dpia(self, dpia_id: str, reviewer_id: str, approved: bool) -> None:
        with self._lock:
            if dpia_id in self._dpias:
                dpia = self._dpias[dpia_id]
                dpia.reviewer_id = reviewer_id
                dpia.status = DPIAStatus.APPROVED if approved else DPIAStatus.REJECTED
                logger.info(f"DPIA {dpia_id} {'APPROVED' if approved else 'REJECTED'} by {reviewer_id}")


# Module-level singleton
risk_register = RiskRegister()
