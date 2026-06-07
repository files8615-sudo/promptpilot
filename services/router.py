from __future__ import annotations

import hashlib
import logging
from typing import Any

from domain.models import PromptRequest
from services.trust_assurance import _load_recent_workflow_traces, _calculate_bayesian_trust, _safe_float

logger = logging.getLogger(__name__)

async def intercept_and_optimize_route(prompt_request: PromptRequest, user_id: str, trace_id: str = "") -> None:
    """
    Dynamic Cost-Optimizer Middleware.
    Evaluates historical trust and maturity for a workflow, and downgrades
    to a cheaper model if the trust is high enough.
    Leaves 5% of runs on the Golden Model to check for drift (deterministic).
    """
    workflow_id = getattr(prompt_request, "workflow_profile", "general")
    if not workflow_id:
        workflow_id = "general"

    # Load historical traces for this workflow to check trust
    history = await _load_recent_workflow_traces(
        user_id=user_id,
        org_id=getattr(prompt_request, "organization_id", None),
        workflow_id=workflow_id,
        current_trace_id="",
        target_evidence_class="modeled",
    )

    alpha = 1
    beta = 1
    for item in history:
        delta = (item.get("roi_audit") or {}).get("delta") or {}
        trust = (item.get("roi_audit") or {}).get("trust_signals") or {}
        quality_delta = _safe_float(delta.get("quality_delta"), 0.0)
        
        if bool(trust.get("fallback_triggered")) or quality_delta <= -1.0:
            beta += 1
        else:
            alpha += 1

    bayesian_stats = _calculate_bayesian_trust(alpha, beta)
    trust_score = bayesian_stats["mean_score"]
    trust_maturity = bayesian_stats["maturity"]

    # Logic: If trust_score > 0.94 AND trust_maturity > 0.85 for this specific workflow template,
    # override the model_selection to a lower-cost tier.
    if trust_score > 0.94 and trust_maturity > 0.85:
        # Safety Valve: Deterministic 5% golden-model sampling based on hash of
        # (trace_id, workflow_id).  Reproducible and observable in traces.
        sample_hash = int(hashlib.sha256(f"{trace_id}:{workflow_id}".encode()).hexdigest(), 16)
        is_golden_run = (sample_hash % 20) == 0
        logger.info(
            "Trust-based routing: trust=%.3f maturity=%.3f golden_run=%s workflow=%s trace=%s",
            trust_score, trust_maturity, is_golden_run, workflow_id, trace_id,
        )
        if is_golden_run:
            # Golden Model verification run (skip downgrade)
            prompt_request.intelligent_routing_downgraded = False
            return
            
        # Downgrade to cheaper compute
        prompt_request.original_model_name = prompt_request.model_name
        
        # Determine target cheaper model based on current
        if "gpt-4" in prompt_request.model_name.lower():
            prompt_request.model_name = "gpt-4o-mini"
        elif "claude-3-opus" in prompt_request.model_name.lower() or "claude-3-5-sonnet" in prompt_request.model_name.lower():
            prompt_request.model_name = "claude-3-haiku-20240307"
        else:
            # Fallback to a fast/cheap model we know the system supports
            prompt_request.model_name = "llama-3.1-8b-instant"
            prompt_request.model_provider = "groq"
            
        prompt_request.intelligent_routing_downgraded = True

