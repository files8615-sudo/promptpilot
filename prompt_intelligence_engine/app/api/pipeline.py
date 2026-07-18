"""
prompt_intelligence_engine/app/api/pipeline.py
───────────────────────────────────────────────
PromptPilot Intelligence Pipeline API

Endpoint: POST /v1/pipeline/analyze

Accepts a raw prompt + optional file context, runs:
  1. Intent classification (existing IntentService — augmented)
  2. Context budget planning
  3. Cost intelligence
  4. Model routing

Returns a full PipelineAnalysis response that the VS Code extension and
frontend dashboard can consume directly.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from prompt_intelligence_engine.app.services.intent_service import IntentService
from prompt_intelligence_engine.app.services.cost_service import CostService
from prompt_intelligence_engine.app.services.model_router_service import ModelRouterService
from prompt_intelligence_engine.app.services.graph_service import GraphService

router = APIRouter(prefix="/v1/pipeline", tags=["promptpilot-pipeline"])

_intent_svc = IntentService()
_cost_svc   = CostService()
_router_svc = ModelRouterService()
_graph_svc  = GraphService()


# ── Request / Response schemas ────────────────────────────────────────────────

class FileContext(BaseModel):
    model_config = ConfigDict(extra="ignore")
    path: str
    content: str


class PipelineRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    prompt: str = Field(..., min_length=1, max_length=50_000)
    active_file: str | None = None
    token_budget: int = Field(default=8000, ge=500, le=100_000)
    model_preference: str | None = None
    files: list[FileContext] = Field(default_factory=list, max_length=100)


class IntentResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: str
    language: str | None
    framework: str | None
    domain: str | None
    confidence: float
    urgency: str
    constraints: list[str]
    tags: list[str]


class TokenBreakdown(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_tokens: int
    output_tokens_estimate: int
    total_tokens: int
    cost_usd: float
    latency_estimate_ms: int


class SavingsResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tokens_absolute: int
    token_percent: int
    cost_usd: float
    cost_percent: int
    latency_ms: int


class CostEstimateResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    original: TokenBreakdown
    optimized: TokenBreakdown
    savings: SavingsResult
    model: str
    quality_confidence: int
    grade: str
    confidence_interval: list[float]


class FileRelevance(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str
    relevance_score: float
    selection_reason: str
    token_estimate: int
    symbols: list[str]


class ModelRoute(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recommended: str
    display_name: str
    complexity_score: float
    reasoning: str
    alternatives: list[str]
    estimated_quality: int


class PipelineAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: IntentResult
    cost_estimate: CostEstimateResult
    model_route: ModelRoute
    relevant_files: list[FileRelevance]
    total_repo_tokens: int
    optimized_tokens: int
    reduction_percent: int


# ── Route ─────────────────────────────────────────────────────────────────────

@router.post("/analyze", response_model=PipelineAnalysis)
async def analyze_pipeline(payload: PipelineRequest) -> PipelineAnalysis:
    """
    Run the full PromptPilot intelligence pipeline on a prompt.

    Optionally accepts file contents for graph analysis.
    Returns cost estimates, model recommendation, and relevant file ranking.
    """
    # ── Build a minimal PromptRequest compatible with IntentService ──────────
    from prompt_intelligence_engine.app.domain.models import IntentType, PromptRequest, RequestMode

    try:
        pr = PromptRequest(
            prompt=payload.prompt,
            mode=RequestMode.BALANCED,
            metadata={},
        )
        intent_result = await _intent_svc.analyze(pr)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Intent analysis failed: {exc}") from exc

    # ── Graph analysis (if files provided) ───────────────────────────────────
    relevant_files: list[FileRelevance] = []
    total_repo_tokens = 0

    if payload.files:
        file_contents = {f.path: f.content for f in payload.files}
        graph = _graph_svc.build_graph(file_contents)
        total_repo_tokens = sum(n.token_estimate for n in graph.nodes.values())

        ranked = _graph_svc.rank_by_relevance(
            graph,
            intent_type=intent_result.intent.value,
            intent_entities=intent_result.tags,
            intent_domain=None,
            active_file=payload.active_file,
        )

        relevant_files = [
            FileRelevance(
                path=n.path,
                relevance_score=n.relevance_score,
                selection_reason=n.selection_reason,
                token_estimate=n.token_estimate,
                symbols=n.symbols[:20],
            )
            for n in ranked[:20]
        ]
    else:
        # Estimate total repo size from prompt length heuristic
        total_repo_tokens = _cost_svc.estimate_tokens(payload.prompt) * 50

    # ── Context budget: proportional allocation ───────────────────────────────
    budget = payload.token_budget
    threshold_score = 0.25
    candidate_files = [f for f in relevant_files if f.relevance_score >= threshold_score]
    total_score = sum(f.relevance_score for f in candidate_files) or 1.0

    optimized_tokens = 0
    for f in candidate_files:
        prop = f.relevance_score / total_score
        alloc = min(int(budget * prop), f.token_estimate)
        # Apply compression: >50% of file = FULL (100%), else ~35%
        actual = alloc if alloc >= f.token_estimate * 0.5 else int(f.token_estimate * 0.35)
        optimized_tokens += actual

    optimized_tokens = min(optimized_tokens, budget)
    if optimized_tokens == 0:
        optimized_tokens = _cost_svc.estimate_tokens(payload.prompt)

    # ── Cost estimate ─────────────────────────────────────────────────────────
    model = payload.model_preference or "claude-sonnet"
    quality_coverage = len(candidate_files) / max(len(relevant_files), 1) if relevant_files else 0.75

    cost_est = _cost_svc.estimate(
        total_repo_tokens=total_repo_tokens,
        optimized_input_tokens=optimized_tokens,
        intent_type=intent_result.intent.value,
        model=model,
        quality_coverage=quality_coverage,
    )

    # ── Model routing ─────────────────────────────────────────────────────────
    model_rec = _router_svc.recommend(
        intent_type=intent_result.intent.value,
        context_tokens=optimized_tokens,
        entity_count=len(intent_result.tags),
        urgency=intent_result.risk_level.upper() if intent_result.risk_level else "MEDIUM",
        constraint_count=len(intent_result.constraints),
        user_preference=payload.model_preference,
    )

    reduction_pct = int((1 - optimized_tokens / max(total_repo_tokens, 1)) * 100)

    return PipelineAnalysis(
        intent=IntentResult(
            type=intent_result.intent.value,
            language=None,
            framework=None,
            domain=None,
            confidence=intent_result.confidence,
            urgency="MEDIUM",
            constraints=intent_result.constraints,
            tags=intent_result.tags,
        ),
        cost_estimate=CostEstimateResult(
            original=TokenBreakdown(**vars(cost_est.original)),
            optimized=TokenBreakdown(**vars(cost_est.optimized)),
            savings=SavingsResult(**vars(cost_est.savings)),
            model=cost_est.model,
            quality_confidence=cost_est.quality_confidence,
            grade=cost_est.grade,
            confidence_interval=list(cost_est.confidence_interval),
        ),
        model_route=ModelRoute(
            recommended=model_rec.recommended,
            display_name=model_rec.display_name,
            complexity_score=model_rec.complexity_score,
            reasoning=model_rec.reasoning,
            alternatives=model_rec.alternatives,
            estimated_quality=model_rec.estimated_quality,
        ),
        relevant_files=relevant_files,
        total_repo_tokens=total_repo_tokens,
        optimized_tokens=optimized_tokens,
        reduction_percent=reduction_pct,
    )
