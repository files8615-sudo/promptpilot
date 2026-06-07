import enum
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import logging

logger = logging.getLogger(__name__)

# ── 1. KPI Framework ──────────────────────────────────────────────────────────

class WorkflowKPI(str, enum.Enum):
    SUPPORT_RESOLUTION = "support_resolution"
    EXTRACTION_ACCURACY = "extraction_accuracy"
    COMPLIANCE_VIOLATION = "compliance_violation"
    SALES_CONVERSION = "sales_conversion"
    GENERAL_SUCCESS = "general_success"

class BusinessOutcome(str, enum.Enum):
    SUCCESS = "success"
    FAILURE = "failure"
    HUMAN_OVERRIDE = "human_override"

# ── 2. Failure Classification System ──────────────────────────────────────────

class FailureSeverity(str, enum.Enum):
    LOW = "low"             # e.g., Minor formatting, tone mismatch
    MEDIUM = "medium"       # e.g., Missing optional field, requires minor human edit
    HIGH = "high"           # e.g., Failed resolution, escalated to human agent
    CRITICAL = "critical"   # e.g., Policy violation, hallucinated financial data

class FailureType(str, enum.Enum):
    # Support
    ESCALATION = "escalation"
    POOR_CSAT = "poor_csat"
    
    # Extraction
    SCHEMA_MISMATCH = "schema_mismatch"
    MISSING_REQUIRED_FIELD = "missing_required_field"
    
    # Compliance
    POLICY_VIOLATION = "policy_violation"
    FALSE_POSITIVE = "false_positive"
    
    # General
    HALLUCINATION = "hallucination"
    FORMATTING_ERROR = "formatting_error"
    TIMEOUT = "timeout"


@dataclass
class FailureEvent:
    failure_type: FailureType
    severity: FailureSeverity
    reason: str
    metadata: Dict[str, Any] = field(default_factory=dict)


# ── 3. Evaluation Pipeline (Outcome-Based) ────────────────────────────────────

@dataclass
class OutcomeEvalResult:
    """Replaces proxy quality scoring with ground-truth business outcomes."""
    workflow_kpi: WorkflowKPI
    outcome: BusinessOutcome
    kpi_value: float = 0.0  # 1.0 for success, 0.0 for failure, or continuous (e.g., CSAT 4.5)
    
    # Failure tracking
    failure_events: List[FailureEvent] = field(default_factory=list)
    human_override_required: bool = False
    
    # Auxiliary signals (LLM Judge is now demoted to a secondary signal)
    auxiliary_judge_score: float = 0.0
    
    @property
    def is_successful(self) -> bool:
        return self.outcome == BusinessOutcome.SUCCESS and not self.human_override_required

    def to_dict(self) -> Dict[str, Any]:
        return {
            "workflow_kpi": self.workflow_kpi.value,
            "outcome": self.outcome.value,
            "kpi_value": self.kpi_value,
            "human_override_required": self.human_override_required,
            "is_successful": self.is_successful,
            "failure_events": [
                {
                    "type": f.failure_type.value,
                    "severity": f.severity.value,
                    "reason": f.reason
                } for f in self.failure_events
            ],
            "auxiliary_judge_score": self.auxiliary_judge_score
        }


# ── 4. Comparison & Reporting Layer ───────────────────────────────────────────

@dataclass
class ABRoiReport:
    """Compares baseline vs optimized system using real outcomes."""
    baseline_success_rate: float
    optimized_success_rate: float
    baseline_override_rate: float
    optimized_override_rate: float
    
    # Real business cost considers human override cost
    baseline_total_cost_usd: float
    optimized_total_cost_usd: float
    net_savings_usd: float
    
    quality_delta_pct: float
    override_delta_pct: float
    
    # Aggregated failures
    top_failure_types: Dict[str, int] = field(default_factory=dict)


class OutcomeEvaluator:
    """
    Evaluates real business outcomes. 
    Can be used synchronously for deterministic workflows (e.g., Extraction schema matching),
    or asynchronously for delayed outcomes (e.g., Support CSAT via webhook).
    """
    
    def evaluate_extraction(self, output_json: dict, required_schema: dict) -> OutcomeEvalResult:
        """Deterministic evaluation for extraction workloads."""
        failures = []
        for key in required_schema.get("required", []):
            if key not in output_json:
                failures.append(
                    FailureEvent(
                        failure_type=FailureType.MISSING_REQUIRED_FIELD,
                        severity=FailureSeverity.MEDIUM,
                        reason=f"Missing required field: {key}"
                    )
                )
        
        if failures:
            return OutcomeEvalResult(
                workflow_kpi=WorkflowKPI.EXTRACTION_ACCURACY,
                outcome=BusinessOutcome.FAILURE,
                kpi_value=0.0,
                human_override_required=True,
                failure_events=failures
            )
            
        return OutcomeEvalResult(
            workflow_kpi=WorkflowKPI.EXTRACTION_ACCURACY,
            outcome=BusinessOutcome.SUCCESS,
            kpi_value=1.0,
            human_override_required=False
        )

    def record_async_outcome(self, 
                             trace_id: str, 
                             kpi: WorkflowKPI, 
                             outcome: BusinessOutcome,
                             kpi_value: float = 1.0,
                             requires_override: bool = False,
                             failures: List[FailureEvent] = None) -> OutcomeEvalResult:
        """
        Records an asynchronous business outcome (e.g., a human agent took over a support chat).
        This data would be saved to the database against the trace_id.
        """
        # In a real implementation, this persists to DB/Redis
        result = OutcomeEvalResult(
            workflow_kpi=kpi,
            outcome=outcome,
            kpi_value=kpi_value,
            human_override_required=requires_override,
            failure_events=failures or []
        )
        logger.info(f"Recorded business outcome for trace {trace_id}: {result.outcome.value}")
        return result

    def generate_comparison_report(self, 
                                   baseline_outcomes: List[OutcomeEvalResult], 
                                   optimized_outcomes: List[OutcomeEvalResult],
                                   baseline_llm_cost: float,
                                   optimized_llm_cost: float,
                                   human_override_cost_per_event: float = 5.0) -> ABRoiReport:
        """
        Calculates true business ROI. Includes the cost of human overrides in the total cost.
        """
        def _calc_stats(outcomes: List[OutcomeEvalResult]):
            if not outcomes:
                return 0.0, 0.0, 0.0
            successes = sum(1 for o in outcomes if o.is_successful)
            overrides = sum(1 for o in outcomes if o.human_override_required)
            return (successes / len(outcomes)), (overrides / len(outcomes)), overrides

        b_success_rate, b_override_rate, b_overrides = _calc_stats(baseline_outcomes)
        o_success_rate, o_override_rate, o_overrides = _calc_stats(optimized_outcomes)

        # True cost = LLM Cost + (Number of Human Overrides * Cost Per Override)
        b_total_cost = baseline_llm_cost + (b_overrides * human_override_cost_per_event)
        o_total_cost = optimized_llm_cost + (o_overrides * human_override_cost_per_event)

        # Aggregate failures
        failure_counts = {}
        for o in optimized_outcomes:
            for f in o.failure_events:
                failure_counts[f.failure_type.value] = failure_counts.get(f.failure_type.value, 0) + 1

        return ABRoiReport(
            baseline_success_rate=b_success_rate,
            optimized_success_rate=o_success_rate,
            baseline_override_rate=b_override_rate,
            optimized_override_rate=o_override_rate,
            baseline_total_cost_usd=b_total_cost,
            optimized_total_cost_usd=o_total_cost,
            net_savings_usd=b_total_cost - o_total_cost,
            quality_delta_pct=(o_success_rate - b_success_rate) * 100,
            override_delta_pct=(o_override_rate - b_override_rate) * 100,
            top_failure_types=dict(sorted(failure_counts.items(), key=lambda item: item[1], reverse=True)[:3])
        )
