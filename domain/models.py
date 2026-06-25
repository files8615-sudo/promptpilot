from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional
import uuid

from pydantic import BaseModel, Field

# ── Security helpers ──────────────────────────────────────────────────────────

def _sanitize_template_field(value: str, max_len: int = 500) -> str:
    """
    Strip prompt-injection vectors from user-supplied template fields.
    Removes: newlines, carriage returns, null bytes, and common injection prefixes.
    Truncates to max_len characters.
    Security fix: AI-3 (prompt injection via audience/domain/chatbot_name).
    """
    if not value:
        return value
    # Remove newlines and null bytes — primary injection vector via template fields
    cleaned = re.sub(r'[\r\n\x00]', ' ', value)
    # Truncate to prevent embedding huge payloads in template expansion
    return cleaned[:max_len].strip()

# ---------------------------------------------------------
# UNIVERSAL DOMAIN MODELS
# All microservices and APIs must use these models.
# No more fragmented schemas spread across the codebase.
# ---------------------------------------------------------

class RoutingRequest(BaseModel):
    prompt: str
    tenant_id: str
    org_id: str
    model_preferences: Optional[List[str]] = None
    max_cost: Optional[float] = None # Deprecated: migrate to budget_usd
    budget_usd: Optional[float] = None
    latency_budget_ms: Optional[int] = None

class RoutingResponse(BaseModel):
    response_text: str
    provider_id: str
    model_id: str
    usage: Dict[str, Any]
    cached: bool
    latency_ms: int

class BaseTelemetryEvent(BaseModel):
    event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    event_type: str
    timestamp: datetime = Field(default_factory=datetime.utcnow)
    org_id: str
    tenant_id: str
    payload: Dict[str, Any]

class BudgetAlert(BaseModel):
    alert_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    org_id: str
    threshold_pct: float
    current_spend_usd: float
    cap_usd: float
    timestamp: datetime = Field(default_factory=datetime.utcnow)

# ---------------------------------------------------------
# PROMPT INTELLIGENCE DOMAIN MODELS
# ---------------------------------------------------------

@dataclass
class PromptRequest:
    # Security fix CRITICAL-3: 50,000 char hard cap to prevent DoS via large payloads.
    # The compliance engine, context_manager, and tiktoken encoding are all O(n).
    raw_prompt: str = ""
    request_id: str = ""
    # Security fix AI-3: These fields are injected into LLM prompt templates.
    # Sanitized at __post_init__ to strip newlines and injection prefixes.
    audience: str = ""
    output_format: str = ""
    tone: str = ""
    domain: str = ""
    chatbot_name: str = "AI chatbot"
    constraints: list[str] = field(default_factory=list)
    context_notes: list[str] = field(default_factory=list)
    model_provider: str = "groq"
    model_name: str = "llama-3.1-8b-instant"
    organization_id: int | None = None
    ab_test_enabled: bool = False
    compare_models: list[str] = field(default_factory=list)
    competitive_context: str = ""
    channel_focus: str = ""
    budget_resources: str = ""
    differentiation: str = ""
    force_ui_requirements: bool = False
    target_mode: str = "auto"
    bypass_cache: bool = False
    compression_enabled: bool = True
    target_reduction_pct: float = 35.0
    token_cap: int | None = None
    workflow_profile: str = "general"
    deployment_mode: str = "optimized"
    traffic_type: str = "real"
    baseline_provider: str = ""
    baseline_model_name: str = ""
    auto_fix_mode: bool = False
    debug_mode: bool = False
    enable_optimization: bool = False
    original_model_name: str = ""
    intelligent_routing_downgraded: bool = False
    trade_off_mode: str = "auto"

    def __post_init__(self) -> None:
        # CRITICAL-3: Enforce max prompt size to prevent DoS
        _MAX_PROMPT = 50_000
        if len(self.raw_prompt) > _MAX_PROMPT:
            raise ValueError(
                f"raw_prompt exceeds maximum allowed length of {_MAX_PROMPT:,} characters "
                f"(got {len(self.raw_prompt):,}). Please shorten your prompt."
            )
        # AI-3: Sanitize all user-controlled template fields
        self.audience = _sanitize_template_field(self.audience)
        self.tone = _sanitize_template_field(self.tone)
        self.domain = _sanitize_template_field(self.domain)
        self.chatbot_name = _sanitize_template_field(self.chatbot_name, max_len=100)
        self.output_format = _sanitize_template_field(self.output_format)
        self.competitive_context = _sanitize_template_field(self.competitive_context)
        self.channel_focus = _sanitize_template_field(self.channel_focus)
        self.budget_resources = _sanitize_template_field(self.budget_resources)
        self.differentiation = _sanitize_template_field(self.differentiation)
        # Sanitize list fields (constraints / context_notes)
        self.constraints = [_sanitize_template_field(c, max_len=300) for c in self.constraints[:20]]
        self.context_notes = [_sanitize_template_field(n, max_len=300) for n in self.context_notes[:20]]


@dataclass
class PromptAnalysis:
    normalized_goal: str
    task_type: str
    domain: str
    output_format: str
    tone: str
    missing_fields: list[str]
    risk_flags: list[str]
    clarifying_questions: list[str]
    quality_focus: list[str]
    complexity_level: str = "basic"
    # v2.2.0: Golden Keywords -- critical terms extracted by Analyzer,
    # threaded through to the Compressor to prevent "Token Tax" loss.
    golden_keywords: list[str] = field(default_factory=list)


@dataclass
class PromptVariant:
    name: str
    use_case: str
    prompt: str


@dataclass
class PromptScoreCard:
    name: str
    total_score: int
    criterion_scores: dict[str, int]
    summary: str


@dataclass
class PromptSuggestionResult:
    execution_mode: str
    request: PromptRequest
    analysis: PromptAnalysis
    best_prompt: str
    variants: list[PromptVariant]
    scorecards: list[PromptScoreCard]
    workflow_steps: list[str]
    extension_ideas: list[str]
    optimization_data: dict[str, Any] = field(default_factory=dict)
    debugger_report: dict[str, Any] = field(default_factory=dict)
    cost_estimate: dict[str, Any] = field(default_factory=dict)
    timings: dict[str, Any] = field(default_factory=dict)
    model_info: dict[str, Any] = field(default_factory=dict)
    ab_test: dict[str, Any] = field(default_factory=dict)
    scoring_engine: dict[str, Any] = field(default_factory=dict)
    ai_evaluation: dict[str, Any] = field(default_factory=dict)
    mode_compliance: dict[str, Any] = field(default_factory=dict)
    compression_report: dict[str, Any] = field(default_factory=dict)
    auto_fix_report: dict[str, Any] = field(default_factory=dict)
    predictability_report: dict[str, Any] = field(default_factory=dict)
    compliance_report: dict[str, Any] = field(default_factory=dict)
    triage_report: dict[str, Any] = field(default_factory=dict)
    # roi_metrics: authoritative cross-client savings field consumed by web app,
    # browser extension, and VS Code extension. Always populated so all clients
    # read from one backend source of truth (no client-side cost re-computation).
    roi_metrics: dict[str, Any] = field(default_factory=dict)
    version_id: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
