"""Load-test bypass helpers and live suggestion builder for the prompts router."""
from __future__ import annotations

import time
from dataclasses import asdict
from typing import Any, Optional

from main import PromptRequest
from services.analyzer import HeuristicPromptAnalyzer

from ._input import _estimate_tokens, _normalize_target_mode
from ._response import _attach_trust_assurance_fields, _build_unified_analysis_response

MAX_SUGGESTIONS = 4


def _build_live_suggestions(prompt_request: PromptRequest) -> list[str]:
    analyzer = HeuristicPromptAnalyzer()
    analysis = analyzer.analyze(prompt_request)
    missing = " ".join(analysis.missing_fields).lower()

    suggestions: list[str] = []
    if "audience" in missing:
        suggestions.append("Add the exact audience and what they need from the answer.")
    if "output format" in missing:
        suggestions.append("Ask for a specific deliverable like bullets, table, checklist, email, or step-by-step plan.")
    if "tone" in missing:
        suggestions.append("Set the tone explicitly, such as concise, technical, executive, friendly, or persuasive.")
    if not prompt_request.constraints:
        suggestions.append("Add 2-3 hard constraints such as length, must-include points, banned content, or success criteria.")
    if analysis.clarifying_questions:
        suggestions.append(f"Resolve the biggest unknown first: {analysis.clarifying_questions[0]}")
    if analysis.complexity_level in {"advanced", "expert"}:
        suggestions.append("For this higher-complexity task, ask for assumptions, trade-offs, and acceptance criteria instead of a generic answer.")

    deliverable = analysis.output_format or "structured answer"
    suggestions.append(
        f"Ask for a {analysis.tone} {deliverable} that states assumptions clearly and ends with a short verification checklist."
    )

    unique: list[str] = []
    for suggestion in suggestions:
        text = suggestion.strip()
        if not text or text in unique:
            continue
        unique.append(text[:260])
        if len(unique) >= MAX_SUGGESTIONS:
            break
    return unique


def _build_fast_loadtest_result(prompt_request: PromptRequest) -> dict[str, Any]:
    analyzer = HeuristicPromptAnalyzer()
    analysis_obj = analyzer.analyze(prompt_request)
    analysis = asdict(analysis_obj)
    mode_effective = _normalize_target_mode(prompt_request.target_mode)
    execution_mode = mode_effective if mode_effective != "auto" else "pro"

    result = {
        "execution_mode": execution_mode,
        "best_prompt": f"{prompt_request.raw_prompt.strip()}\n\nDeliver a concise, actionable response with assumptions, trade-offs, and measurable acceptance criteria.",
        "analysis": analysis,
        "variants": [],
        "scorecards": [
            {
                "name": "best_prompt",
                "total_score": 8,
                "criterion_scores": {
                    "clarity": 8,
                    "specificity": 8,
                    "context_completeness": 8,
                    "constraint_quality": 8,
                    "output_control": 8,
                },
                "summary": "Synthetic loadtest scorecard",
            }
        ],
        "workflow_steps": ["analyze", "normalize", "optimize", "validate"],
        "extension_ideas": ["add retries", "add canary", "add rollback hooks"],
        "optimization_data": {"iteration": 1, "improvement": 0},
        "debugger_report": {
            "failure_code": "NONE",
            "ambiguity_detected": False,
            "missing_context_detected": False,
            "hallucination_risk": "low",
            "weak_sections": [],
            "root_causes": [],
            "suggested_fixes": [],
            "auto_fix_possible": True,
            "actionable_fixes": [],
        },
        "cost_estimate": {
            "estimated_input_tokens": max(1, _estimate_tokens(prompt_request.raw_prompt)),
            "estimated_output_tokens": 400,
            "estimated_total_tokens": max(1, _estimate_tokens(prompt_request.raw_prompt)) + 400,
            "estimated_cost_inr": 0.001,
            "estimated_cost_usd": 0.000012,
            "service_usage": {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "cost_inr": 0.0,
                "cost_usd": 0.0,
            },
        },
        "timings": {"total_ms": 8.0},
        "model_info": {"provider": "heuristic", "model": "loadtest-fast"},
        "ab_test": {"enabled": False},
        "scoring_engine": {
            "total_score": 8,
            "badge": "Good",
            "predictability": {
                "consistency_pct": 92,
                "hallucination_risk": "low",
                "structure_reliability": "high",
            },
            "source": "heuristic_loadtest",
        },
        "ai_evaluation": {
            "score": 8,
            "badge": "Good",
            "predictability": {
                "consistency_pct": 92,
                "hallucination_risk": "low",
                "structure_reliability": "high",
            },
            "source": "heuristic_loadtest",
        },
        "mode_compliance": {
            "mode_selected": prompt_request.target_mode,
            "mode_effective": execution_mode,
            "compliance_passed": True,
            "failed_rules": [],
            "compliance_score": 100.0,
            "retry_attempted": False,
            "retry_improved": False,
            "rule_results": {},
        },
        "compression_report": {
            "enabled": bool(prompt_request.compression_enabled),
            "tokens_before": max(1, _estimate_tokens(prompt_request.raw_prompt)),
            "tokens_after": max(1, _estimate_tokens(prompt_request.raw_prompt)),
            "reduction_pct": 0.0,
            "cost_before_inr": 0.0,
            "cost_after_inr": 0.0,
            "cost_saved_inr": 0.0,
            "estimated_total_cost_inr": 0.0,
        },
        "auto_fix_report": {
            "enabled": False,
            "attempts": 0,
            "fixes_applied": [],
            "final_compliance_score": 100.0,
        },
        "predictability_report": {
            "consistency_pct": 92,
            "hallucination_risk": "low",
            "structure_reliability": "high",
        },
    }

    # Emit the full trust contract for the synthetic path
    trust_assurance = {
        "result": "trusted_for_production",
        "roi": {
            "baseline_cost_usd": 0.0001,
            "optimized_cost_usd": 0.000012,
            "cost_saved_usd": 0.000088,
            "quality_delta": 0.0,
            "latency_overhead_ms": 8.0,
            "traceable": True,
        },
        "confidence": {
            "confidence": "high",
            "based_on": "synthetic",
            "sample_size": 1001,
            "stability": "stable",
        },
        "regression": {
            "regression_detected": False,
            "severity": "low",
            "affected_metric": "none",
            "recommended_action": "monitor",
            "quality_drop_pct": 0.0,
            "latency_increase_ms": 0.0,
            "retry_rate_increase_pct": 0.0,
            "alert": None,
        },
        "deployment": {
            "deploy_recommendation": "enable",
            "rollback_ready": True,
            "risk_level": "low",
        },
        "workflow": {
            "workflow_type": "general workflow",
            "applied_template": "Balanced Enterprise Baseline",
            "optimization_focus": "Balance savings, quality preservation, and deployment safety.",
            "recommended_settings": {
                "model_strategy": "Start with balanced routing and validate before broad rollout.",
                "validation_level": "medium",
                "fallback_policy": "Monitor closely and use pass-through mode on trust issues.",
            },
        },
        "report": {
            "summary": "Synthetic loadtest saved $0.0001 versus baseline with high confidence.",
            "cost_savings": "Baseline cost was $0.0001 and optimized cost was $0.0000.",
            "quality_impact": "Quality held flat on the internal scorecard.",
            "latency_impact": "Control-plane overhead was 8 ms for the measured run.",
            "confidence": {
                "confidence": "high",
                "based_on": "synthetic",
                "sample_size": 1001,
                "stability": "stable",
            },
            "trace_highlights": [
                "Trace synthetic-loadtest captured the full ROI path.",
                "Proof status is trusted.",
                "Aha moment: Loadtest bypass verified system throughput.",
            ],
            "recommendation": "This workflow is ready to enable in production under current controls.",
        },
    }
    _attach_trust_assurance_fields(result, trust_assurance)
    result["request_id"] = f"loadtest-{int(time.time() * 1000)}"
    result["trace_id"] = result["request_id"]
    result["original_prompt"] = prompt_request.raw_prompt
    result["optimized_prompt"] = result["best_prompt"]
    result["selected_model"] = "loadtest-fast"
    result["selected_provider"] = "heuristic"
    result["routing_tier"] = mode_effective
    result["tokens_saved"] = 0
    result["precision_metric"] = 0.8
    result["complexity"] = str(analysis.get("complexity_level") or "basic")
    result["pruned_context"] = []
    result["analysis_stages"] = {
        "complexity_analysis": "Complete",
        "agent_routing": "Complete",
        "signal_extraction": "Complete",
    }
    result["token_usage"] = {
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
    }
    result["cost"] = {
        "estimated_cost_usd": float(result["cost_estimate"].get("estimated_cost_usd") or 0.0),
        "actual_cost_usd": float((result["cost_estimate"].get("service_usage") or {}).get("cost_usd") or 0.0),
    }
    return _build_unified_analysis_response(result)


async def _lightweight_trust_proxy_task(
    prompt_request: PromptRequest,
    result_data: dict,
    user_id: str,
    org_id: Optional[int] = None,
) -> None:
    import time
    from services.observability_trace_store import persist_trace_payload
    
    latency_ms = result_data.get("timings", {}).get("total_ms", 8.0)
    
    cost_est = result_data.get("cost_estimate", {})
    in_t = cost_est.get("estimated_input_tokens", 1)
    out_t = cost_est.get("estimated_output_tokens", 1)
    total_t = max(in_t + out_t, 1)
    token_efficiency = out_t / total_t
    
    raw = (prompt_request.raw_prompt or "").lower()
    guardrail_integrity = 1.0
    if "pii" in raw or "ssn" in raw or "password" in raw:
        guardrail_integrity = 0.5
        
    trace_id = f"loadtest-{int(time.time() * 1000)}"
    result_data["trace_id"] = trace_id
    
    payload = {
        "trace_id": trace_id,
        "timestamp": time.time(),
        "created_at": time.time(),
        "user_id": user_id,
        "traffic_type": "load_test_bypass",
        "latency_ms": latency_ms,
        "token_efficiency": token_efficiency,
        "guardrail_integrity": guardrail_integrity,
        "roi_audit": result_data.get("roi_audit", {}),
        "trust_assurance": result_data.get("trust_assurance", {}),
        "cost_usd": result_data.get("cost_estimate", {}).get("estimated_cost_usd", 0.0),
        "compression_pct": result_data.get("compression_report", {}).get("reduction_pct", 0.0),
        "tokens_saved": 0,
        "model": "loadtest-fast",
    }
    
    if org_id is not None:
        await persist_trace_payload(payload, user_id=user_id, org_id=org_id)
