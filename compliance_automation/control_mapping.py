"""
compliance_automation.control_mapping
=====================================
ISO 27001 and SOC 2 Control Mapping Engine.

Correlates internal system controls to global compliance frameworks.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional


class Framework(str, Enum):
    ISO_27001 = "ISO 27001"
    SOC_2     = "SOC 2"
    GDPR      = "GDPR"


class ControlStatus(str, Enum):
    EFFECTIVE    = "effective"
    DEGRADED     = "degraded"
    INEFFECTIVE  = "ineffective"
    NOT_EVALUATED = "not_evaluated"


@dataclass
class InternalControl:
    """An internal technical or administrative control."""
    id: str
    name: str
    description: str
    status: ControlStatus = ControlStatus.NOT_EVALUATED
    last_evaluated_at: float = 0.0


@dataclass
class ComplianceRequirement:
    """A requirement from an external framework (e.g., ISO 27001 A.9)."""
    id: str
    framework: Framework
    title: str
    description: str
    mapped_internal_controls: List[str] = field(default_factory=list)
    
    @property
    def status(self) -> ControlStatus:
        """Requirement status is governed by the weakest mapped internal control."""
        if not self.mapped_internal_controls:
            return ControlStatus.NOT_EVALUATED
            
        status_rank = {
            ControlStatus.INEFFECTIVE: 0,
            ControlStatus.DEGRADED: 1,
            ControlStatus.NOT_EVALUATED: 2,
            ControlStatus.EFFECTIVE: 3
        }
        
        weakest = ControlStatus.EFFECTIVE
        for c_id in self.mapped_internal_controls:
            ctrl = control_matrix.get_control(c_id)
            if ctrl and status_rank[ctrl.status] < status_rank[weakest]:
                weakest = ctrl.status
        return weakest


class ControlMatrix:
    """Manages the relationship between internal controls and framework requirements."""
    
    def __init__(self):
        self._internal_controls: Dict[str, InternalControl] = {}
        self._requirements: Dict[str, ComplianceRequirement] = {}

    def register_control(self, control: InternalControl) -> None:
        self._internal_controls[control.id] = control

    def get_control(self, control_id: str) -> Optional[InternalControl]:
        return self._internal_controls.get(control_id)

    def register_requirement(self, req: ComplianceRequirement) -> None:
        self._requirements[req.id] = req

    def update_control_status(self, control_id: str, status: ControlStatus, ts: float) -> None:
        if control_id in self._internal_controls:
            self._internal_controls[control_id].status = status
            self._internal_controls[control_id].last_evaluated_at = ts

    def generate_matrix_report(self, framework: Framework) -> Dict[str, str]:
        """Generates a summary report for a specific framework."""
        report = {}
        for req in self._requirements.values():
            if req.framework == framework:
                report[req.id] = req.status.value
        return report


# Module-level singleton
control_matrix = ControlMatrix()

# ─────────────────────────────────────────────
# Default Mappings Initializer
# ─────────────────────────────────────────────

def _initialize_defaults():
    # Register internal controls
    control_matrix.register_control(InternalControl("INT-AC-01", "RBAC Engine", "Role-based access control for tools", ControlStatus.EFFECTIVE))
    control_matrix.register_control(InternalControl("INT-LOG-01", "Tamper-evident Logging", "Immutable audit telemetry", ControlStatus.EFFECTIVE))
    control_matrix.register_control(InternalControl("INT-DR-01", "Regional Failover", "Active-passive DR architecture", ControlStatus.EFFECTIVE))
    
    # ISO 27001
    control_matrix.register_requirement(ComplianceRequirement(
        "ISO-A.9", Framework.ISO_27001, "Access Control", "Limit access to authorized users.", ["INT-AC-01"]
    ))
    control_matrix.register_requirement(ComplianceRequirement(
        "ISO-A.12", Framework.ISO_27001, "Operations Security", "Logging and monitoring of facilities.", ["INT-LOG-01"]
    ))
    
    # SOC 2
    control_matrix.register_requirement(ComplianceRequirement(
        "SOC2-CC6", Framework.SOC_2, "Logical and Physical Access", "System restricts logical access.", ["INT-AC-01"]
    ))
    control_matrix.register_requirement(ComplianceRequirement(
        "SOC2-A1", Framework.SOC_2, "Availability", "System is maintained available for operation.", ["INT-DR-01"]
    ))

_initialize_defaults()
