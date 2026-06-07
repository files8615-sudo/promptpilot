"""
Unified Response Schema -- Single Source of Truth
=================================================
All backend response paths MUST pass through this schema validation.
Any field missing from this contract is a cross-platform consistency bug.

Consumed by:
  - Web App (React) -> PromptDiffPanel, HistoryDataGrid, ROIIndicators
  - VS Code Extension -> AnalysisPanel.tsx, store.ts::recordBackendROI
  - Browser Extension -> AnalysisResult.jsx
"""
from __future__ import annotations

from typing import Any, Optional
from pydantic import BaseModel, Field, field_validator


class ROIMetrics(BaseModel):
    """Backend-authoritative ROI. Clients MUST NOT re-compute these values."""
    tokens_saved: int = 0
    cost_saved_usd: float = 0.0
    compression_pct: float = 0.0
    quality_delta: int = 0
    retries_avoided: int = 0
    actual_cost_usd: float = 0.0
    control_plane_overhead_ms: int = 0


class CompressionReport(BaseModel):
    enabled: bool = True
    tokens_before: int = 0
    tokens_after: int = 0
    reduction_pct: float = 0.0
    cost_before_inr: float = 0.0
    cost_after_inr: float = 0.0
    cost_saved_inr: float = 0.0
    estimated_total_cost_inr: float = 0.0


class PredictabilityReport(BaseModel):
    consistency_pct: int = 80
    hallucination_risk: str = "medium"
    structure_reliability: str = "medium"
    estimated_retries_avoided: int = 0


class TokenUsage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


class CostInfo(BaseModel):
    estimated_cost_usd: float = 0.0
    actual_cost_usd: float = 0.0


class AnalysisStages(BaseModel):
    complexity_analysis: str = "Complete"
    agent_routing: str = "Complete"
    signal_extraction: str = "Complete"


class ModelInfo(BaseModel):
    provider: str = ""
    model: str = ""
    tier: str = ""


class UnifiedAnalysisResponse(BaseModel):
    """
    The canonical response schema for /analyze-prompt.
    
    INVARIANT: Both the heuristic pipeline (main.py) and the AEE pipeline
    (_response.py) MUST produce responses that validate against this schema.
    
    Any field marked as required (no default) is a hard contract --
    omitting it will fail validation and break cross-client consistency.
    """
    # Identifiers
    request_id: str
    trace_id: str
    id: str = ""

    # Core content
    original_prompt: str
    optimized_prompt: str
    raw_prompt: str = ""
    best_prompt: str = ""

    # Routing
    selected_model: str = ""
    selected_provider: str = ""
    routing_tier: str = ""
    execution_mode: str = "auto"

    # Metrics (backend-authoritative)
    tokens_saved: int = 0
    precision_metric: float = 0.0
    complexity: str = "basic"
    pruned_context: list[str] = Field(default_factory=list)

    # Structured sub-objects (all required for cross-platform parity)
    analysis_stages: AnalysisStages = Field(default_factory=AnalysisStages)
    token_usage: TokenUsage = Field(default_factory=TokenUsage)
    cost: CostInfo = Field(default_factory=CostInfo)
    model_info: ModelInfo = Field(default_factory=ModelInfo)

    # ROI -- the single source of truth for all financial data
    roi_metrics: ROIMetrics = Field(default_factory=ROIMetrics)
    compression_report: CompressionReport = Field(default_factory=CompressionReport)
    predictability_report: PredictabilityReport = Field(default_factory=PredictabilityReport)
    roi_audit: dict[str, Any] = Field(default_factory=dict)

    # Optional sub-reports
    analysis: dict[str, Any] = Field(default_factory=dict)
    scoring_engine: dict[str, Any] = Field(default_factory=dict)
    ai_evaluation: dict[str, Any] = Field(default_factory=dict)
    mode_compliance: dict[str, Any] = Field(default_factory=dict)
    cost_estimate: dict[str, Any] = Field(default_factory=dict)
    debugger_report: dict[str, Any] = Field(default_factory=dict)
    timings: dict[str, Any] = Field(default_factory=dict)
    ab_test: dict[str, Any] = Field(default_factory=dict)
    auto_fix_report: dict[str, Any] = Field(default_factory=dict)
    compliance_report: dict[str, Any] = Field(default_factory=dict)
    triage_report: dict[str, Any] = Field(default_factory=dict)

    # Presentation
    variants: list[dict[str, Any]] = Field(default_factory=list)
    scorecards: list[dict[str, Any]] = Field(default_factory=list)
    workflow_steps: list[str] = Field(default_factory=list)
    extension_ideas: list[str] = Field(default_factory=list)
    optimization_data: dict[str, Any] = Field(default_factory=dict)

    # Trust layer
    trust_assurance: Optional[dict[str, Any]] = None

    @field_validator("roi_metrics", mode="before")
    @classmethod
    def _coerce_roi_metrics(cls, v: Any) -> Any:
        """Ensure roi_metrics is always a valid object, never None/null."""
        if v is None or not isinstance(v, dict):
            return {}
        return v

    @field_validator("compression_report", mode="before")
    @classmethod
    def _coerce_compression(cls, v: Any) -> Any:
        if v is None or not isinstance(v, dict):
            return {}
        return v

    @field_validator("predictability_report", mode="before")
    @classmethod
    def _coerce_predictability(cls, v: Any) -> Any:
        if v is None or not isinstance(v, dict):
            return {}
        return v

    class Config:
        extra = "allow"  # forward-compatible: ignore unknown fields
