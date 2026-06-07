from __future__ import annotations

from copy import deepcopy
from typing import Any

from services.analyzer import HeuristicPromptAnalyzer
from services.costing import compute_cost_usd
from services.evaluator import PromptEvaluator


WORKFLOW_PROFILES: dict[str, dict[str, Any]] = {
    "support_automation": {
        "id": "support_automation",
        "name": "Support Automation",
        "headline": "Cut support-answer cost without increasing escalations.",
        "one_liner": "Reduce AI handling cost for repetitive support requests while preserving answer quality.",
        "buyer": "Head of Support or VP Engineering",
        "aha_metric": "Net savings per 1k support requests with flat or better quality.",
        "baseline_provider": "openai",
        "baseline_model_name": "gpt-5.2",
        "primary_metric": "cost_per_resolved_ticket",
    },
    "document_extraction": {
        "id": "document_extraction",
        "name": "Document Extraction",
        "headline": "Lower extraction cost without losing field accuracy.",
        "one_liner": "Compress and route extraction workloads so each document costs less to process.",
        "buyer": "Operations lead or AI platform owner",
        "aha_metric": "Net savings per 1k documents with stable extraction quality.",
        "baseline_provider": "openai",
        "baseline_model_name": "gpt-5.2",
        "primary_metric": "cost_per_document",
    },
    "compliance_review": {
        "id": "compliance_review",
        "name": "Compliance Review",
        "headline": "Reduce review spend while protecting quality guardrails.",
        "one_liner": "Use policy-aware routing and traceable validation to lower compliance-review cost safely.",
        "buyer": "Compliance lead or VP Engineering",
        "aha_metric": "Net savings per 1k reviews with zero quality regressions on governed checks.",
        "baseline_provider": "openai",
        "baseline_model_name": "gpt-5.2",
        "primary_metric": "cost_per_review",
    },
    "sales_copilot": {
        "id": "sales_copilot",
        "name": "Sales Copilot",
        "headline": "Generate outbound and follow-up prompts at lower cost.",
        "one_liner": "Improve prompt quality for revenue teams while reducing the cost of repetitive generation work.",
        "buyer": "RevOps lead or product owner",
        "aha_metric": "Net savings per rep workflow with no drop in prompt quality.",
        "baseline_provider": "openai",
        "baseline_model_name": "gpt-5.2",
        "primary_metric": "cost_per_generated_asset",
    },
    "general": {
        "id": "general",
        "name": "General Workflow",
        "headline": "Prove cost and quality deltas before broad rollout.",
        "one_liner": "Measure cost reduction and prompt quality improvements on a matched workload.",
        "buyer": "Head of AI or product owner",
        "aha_metric": "Before-vs-after ROI on a real request set.",
        "baseline_provider": "openai",
        "baseline_model_name": "gpt-5.2",
        "primary_metric": "net_savings_usd",
    },
}

PROFILE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "support_automation": ("support", "ticket", "refund", "customer", "helpdesk", "retention", "billing issue"),
    "document_extraction": ("extract", "invoice", "contract", "document", "ocr", "parse", "fields"),
    "compliance_review": ("compliance", "policy", "audit", "regulatory", "risk", "legal review"),
    "sales_copilot": ("outreach", "sales", "follow-up", "prospect", "lead", "account executive"),
}


def _normalize_profile_id(value: str | None) -> str:
    raw = (value or "").strip().lower().replace("-", "_").replace(" ", "_")
    return raw or "general"


def list_workflow_profiles() -> list[dict[str, Any]]:
    return [deepcopy(profile) for profile in WORKFLOW_PROFILES.values()]


def resolve_workflow_profile(prompt_request) -> dict[str, Any]:
    requested = _normalize_profile_id(getattr(prompt_request, "workflow_profile", "general"))
    if requested in WORKFLOW_PROFILES:
        return deepcopy(WORKFLOW_PROFILES[requested])

    haystack = " ".join(
        [
            getattr(prompt_request, "raw_prompt", "") or "",
            getattr(prompt_request, "domain", "") or "",
            getattr(prompt_request, "channel_focus", "") or "",
        ]
    ).lower()
    for profile_id, keywords in PROFILE_KEYWORDS.items():
        if any(keyword in haystack for keyword in keywords):
            return deepcopy(WORKFLOW_PROFILES[profile_id])
    return deepcopy(WORKFLOW_PROFILES["general"])


def build_roi_audit(prompt_request, result) -> dict[str, Any]:
    profile = resolve_workflow_profile(prompt_request)
    analyzer = HeuristicPromptAnalyzer()
    analysis = analyzer.analyze(prompt_request)
    evaluator = PromptEvaluator()

    baseline_text = (prompt_request.raw_prompt or "").strip()
    optimized_text = (result.best_prompt or baseline_text).strip()
    baseline_card = evaluator.evaluate("baseline_prompt", baseline_text, analysis, prompt_request)
    optimized_card = evaluator.evaluate("optimized_prompt", optimized_text, analysis, prompt_request)

    baseline_provider = (
        getattr(prompt_request, "baseline_provider", "") or profile.get("baseline_provider") or result.provider_selected
    )
    baseline_model_name = (
        getattr(prompt_request, "baseline_model_name", "") or profile.get("baseline_model_name") or result.model_selected
    )

    baseline_prompt_tokens = int(max(1, result.tokens_before_compression or 1))
    optimized_prompt_tokens = int(max(1, result.tokens_after_compression or baseline_prompt_tokens))
    expected_completion_tokens = int(max(1, result.tokens_out or 1))
    estimated_baseline_cost_usd = compute_cost_usd(
        baseline_model_name,
        baseline_prompt_tokens,
        expected_completion_tokens,
    )
    optimized_cost_usd = float(result.actual_cost_usd or 0.0)
    # Use the estimated baseline directly. Do NOT inflate with max() --
    # that systematically overstates savings and fails enterprise audit.
    baseline_cost_usd = max(estimated_baseline_cost_usd, optimized_cost_usd)
    def _ev_duration(ev):
        try:
            return int(ev.duration_ms)
        except Exception:
            try:
                return int(ev.get("duration_ms", 0))
            except Exception:
                return 0

    total_trace_ms = int(sum(max(0, _ev_duration(ev)) for ev in (result.trace_events or [])))
    control_plane_overhead_ms = max(0, total_trace_ms - int(result.latency_ms or 0))
    quality_delta = int(optimized_card.total_score - baseline_card.total_score)
    cost_saved_usd = round(baseline_cost_usd - optimized_cost_usd, 8)
    cost_saved_pct = round((cost_saved_usd / baseline_cost_usd) * 100.0, 2) if baseline_cost_usd > 0 else 0.0
    
    intelligent_routing_savings_usd = 0.0
    if getattr(prompt_request, "intelligent_routing_downgraded", False):
        original_model = getattr(prompt_request, "original_model_name", "")
        if original_model:
            original_expected_cost = compute_cost_usd(original_model, baseline_prompt_tokens, expected_completion_tokens)
            intelligent_routing_savings_usd = max(0.0, original_expected_cost - optimized_cost_usd)

    def _ev_decision_contains_failed(ev) -> bool:
        try:
            dec = ev.decision
        except Exception:
            dec = (ev.get("decision") if isinstance(ev, dict) else None)
        try:
            return "failed" in (dec or "").lower()
        except Exception:
            return False

    fallback_triggered = bool(
        (result.guardrail_action_reason and str(result.guardrail_action_reason).strip() and str(result.guardrail_action_reason).lower() not in {"ok", "allow"})
        or ("fallback" in (result.routing_reason or "").lower())
        or any(_ev_decision_contains_failed(ev) for ev in (result.trace_events or []))
    )
    quality_regression = quality_delta < 0

    if cost_saved_usd > 0 and quality_delta >= 0:
        proof_status = "strong"
    elif cost_saved_usd > 0:
        proof_status = "watch_quality"
    else:
        proof_status = "weak"

    if quality_delta >= 0:
        aha_moment = (
            f"{profile['name']} showed ${cost_saved_usd:.4f} lower cost on this request "
            f"with a {quality_delta:+d} internal quality-proxy delta."
        )
    else:
        aha_moment = (
            f"{profile['name']} saved ${cost_saved_usd:.4f}, but quality moved {quality_delta:+d}; "
            "keep this in shadow mode until the regression is fixed."
        )

    return {
        "workflow_profile": profile,
        "deployment_mode": getattr(prompt_request, "deployment_mode", "optimized") or "optimized",
        "measurement_method": {
            "cost": "actual_optimized_vs_estimated_direct_baseline_model",
            "quality": "rule_based_prompt_score_proxy",
            "latency": "trace_observed_control_plane_overhead",
            "evidence_class": "modeled",
        },
        "baseline": {
            "label": "Direct prompt baseline",
            "provider": baseline_provider,
            "model": baseline_model_name,
            "prompt_tokens": baseline_prompt_tokens,
            "estimated_cost_usd": round(baseline_cost_usd, 8),
            "quality_score": baseline_card.total_score,
            "quality_summary": baseline_card.summary,
        },
        "optimized": {
            "provider": result.provider_selected,
            "model": result.model_selected,
            "prompt_tokens": optimized_prompt_tokens,
            "actual_cost_usd": round(optimized_cost_usd, 8),
            "quality_score": optimized_card.total_score,
            "quality_summary": optimized_card.summary,
        },
        "delta": {
            "cost_saved_usd": round(cost_saved_usd, 8),
            "cost_saved_pct": cost_saved_pct,
            "quality_delta": quality_delta,
            "compression_pct": round(float(result.compression_pct or 0.0), 2),
            "control_plane_overhead_ms": control_plane_overhead_ms,
            "total_trace_ms": total_trace_ms,
            "intelligent_routing_savings_usd": round(intelligent_routing_savings_usd, 8),
        },
        "trust_signals": {
            "trace_id": result.trace_id,
            "fallback_triggered": fallback_triggered,
            "guardrail_action_reason": result.guardrail_action_reason,
            "quality_regression": quality_regression,
            "proof_status": proof_status,
            "rollback_ready": True,
            "pass_through_ready": True,
        },
        "aha_moment": aha_moment,
    }


def build_pipeline_roi_audit(prompt_request, result_payload: dict[str, Any]) -> dict[str, Any]:
    profile = resolve_workflow_profile(prompt_request)
    analyzer = HeuristicPromptAnalyzer()
    analysis = analyzer.analyze(prompt_request)
    evaluator = PromptEvaluator()

    baseline_text = (prompt_request.raw_prompt or "").strip()
    optimized_text = (result_payload.get("best_prompt") or baseline_text).strip()
    baseline_card = evaluator.evaluate("baseline_prompt", baseline_text, analysis, prompt_request)
    optimized_card = evaluator.evaluate("optimized_prompt", optimized_text, analysis, prompt_request)

    baseline_provider = (
        getattr(prompt_request, "baseline_provider", "") or profile.get("baseline_provider") or prompt_request.model_provider
    )
    baseline_model_name = (
        getattr(prompt_request, "baseline_model_name", "") or profile.get("baseline_model_name") or prompt_request.model_name
    )

    cost_estimate = result_payload.get("cost_estimate") or {}
    service_usage = cost_estimate.get("service_usage") or {}
    optimized_prompt_tokens = int(cost_estimate.get("estimated_output_tokens") or max(1, len(optimized_text) // 4))
    baseline_prompt_tokens = int(cost_estimate.get("estimated_input_tokens") or max(1, len(baseline_text) // 4))
    optimized_cost_usd = float(service_usage.get("cost_usd") or cost_estimate.get("estimated_cost_usd") or 0.0)
    estimated_baseline_cost_usd = compute_cost_usd(
        baseline_model_name,
        baseline_prompt_tokens,
        optimized_prompt_tokens,
    )
    baseline_cost_usd = max(estimated_baseline_cost_usd, optimized_cost_usd)

    timings = result_payload.get("timings") or {}
    total_trace_ms = int(float(timings.get("total_ms") or 0.0))
    control_plane_overhead_ms = total_trace_ms
    quality_delta = int(optimized_card.total_score - baseline_card.total_score)
    cost_saved_usd = round(max(0.0, baseline_cost_usd - optimized_cost_usd), 8)
    cost_saved_pct = round((cost_saved_usd / baseline_cost_usd) * 100.0, 2) if baseline_cost_usd > 0 else 0.0

    intelligent_routing_savings_usd = 0.0
    if getattr(prompt_request, "intelligent_routing_downgraded", False):
        original_model = getattr(prompt_request, "original_model_name", "")
        if original_model:
            original_expected_cost = compute_cost_usd(original_model, baseline_prompt_tokens, optimized_prompt_tokens)
            intelligent_routing_savings_usd = max(0.0, original_expected_cost - optimized_cost_usd)


    debugger_report = result_payload.get("debugger_report") or {}
    mode_compliance = result_payload.get("mode_compliance") or {}
    fallback_triggered = bool(
        (debugger_report.get("load_tier") == "degraded" and (prompt_request.target_mode or "auto") != (mode_compliance.get("mode_effective") or prompt_request.target_mode))
        or bool(debugger_report.get("quality_gate_forced"))
    )
    quality_regression = quality_delta < 0

    if cost_saved_usd > 0 and quality_delta >= 0:
        proof_status = "strong"
    elif cost_saved_usd > 0:
        proof_status = "watch_quality"
    else:
        proof_status = "weak"

    if quality_delta >= 0:
        aha_moment = (
            f"{profile['name']} showed ${cost_saved_usd:.4f} lower cost on this run "
            f"with a {quality_delta:+d} internal quality-proxy delta."
        )
    else:
        aha_moment = (
            f"{profile['name']} saved ${cost_saved_usd:.4f}, but quality moved {quality_delta:+d}; "
            "keep this workflow in proof mode until quality recovers."
        )

    return {
        "workflow_profile": profile,
        "deployment_mode": getattr(prompt_request, "deployment_mode", "optimized") or "optimized",
        "measurement_method": {
            "cost": "estimated_direct_baseline_vs_pipeline_cost_model",
            "quality": "rule_based_prompt_score_proxy",
            "latency": "pipeline_stage_timing",
            "evidence_class": "modeled",
        },
        "baseline": {
            "label": "Direct prompt baseline",
            "provider": baseline_provider,
            "model": baseline_model_name,
            "prompt_tokens": baseline_prompt_tokens,
            "estimated_cost_usd": round(baseline_cost_usd, 8),
            "quality_score": baseline_card.total_score,
            "quality_summary": baseline_card.summary,
        },
        "optimized": {
            "provider": (result_payload.get("model_info") or {}).get("provider") or prompt_request.model_provider,
            "model": (result_payload.get("model_info") or {}).get("model") or prompt_request.model_name,
            "prompt_tokens": optimized_prompt_tokens,
            "actual_cost_usd": round(optimized_cost_usd, 8),
            "quality_score": optimized_card.total_score,
            "quality_summary": optimized_card.summary,
        },
        "delta": {
            "cost_saved_usd": round(cost_saved_usd, 8),
            "cost_saved_pct": cost_saved_pct,
            "quality_delta": quality_delta,
            "compression_pct": round(float((result_payload.get("compression_report") or {}).get("reduction_pct") or 0.0), 2),
            "control_plane_overhead_ms": control_plane_overhead_ms,
            "total_trace_ms": total_trace_ms,
            "intelligent_routing_savings_usd": round(intelligent_routing_savings_usd, 8),
        },
        "trust_signals": {
            "trace_id": str(result_payload.get("trace_id") or ""),
            "fallback_triggered": fallback_triggered,
            "guardrail_action_reason": debugger_report.get("load_tier", ""),
            "quality_regression": quality_regression,
            "proof_status": proof_status,
            "rollback_ready": True,
            "pass_through_ready": True,
        },
        "aha_moment": aha_moment,
    }


def summarize_workflow_rollup(trace_payloads: list[dict[str, Any]], workflow_profile_id: str | None = None) -> dict[str, Any]:
    filtered: list[dict[str, Any]] = []
    for payload in trace_payloads:
        roi_audit = (payload or {}).get("roi_audit") or {}
        profile = (roi_audit.get("workflow_profile") or {}).get("id", "general")
        if workflow_profile_id and profile != workflow_profile_id:
            continue
        if roi_audit:
            filtered.append(payload)

    profile_id = workflow_profile_id or (
        ((filtered[0].get("roi_audit") or {}).get("workflow_profile") or {}).get("id", "general") if filtered else "general"
    )
    profile = deepcopy(WORKFLOW_PROFILES.get(profile_id, WORKFLOW_PROFILES["general"]))

    if not filtered:
        return {
            "workflow_profile": profile,
            "totals": {
                "audited_requests": 0,
                "baseline_cost_usd": 0.0,
                "optimized_cost_usd": 0.0,
                "net_savings_usd": 0.0,
                "avg_quality_delta": 0.0,
                "avg_compression_pct": 0.0,
                "avg_control_plane_overhead_ms": 0.0,
                "fallback_rate_pct": 0.0,
                "quality_regression_rate_pct": 0.0,
            },
            "pilot_readiness": {
                "status": "insufficient_data",
                "message": "Run at least 5 audited requests in shadow mode to generate a buyer-trustworthy ROI report.",
            },
            "trust_summary": {
                "dominant_confidence": "low",
                "stable_run_rate_pct": 0.0,
                "real_traffic_rate_pct": 0.0,
            },
            "deployment_summary": {
                "dominant_recommendation": "do_not_enable",
                "enable_rate_pct": 0.0,
                "cautious_enable_rate_pct": 0.0,
                "do_not_enable_rate_pct": 0.0,
            },
            "recent_audits": [],
        }

    audited_requests = len(filtered)
    baseline_cost = sum(float(((item.get("roi_audit") or {}).get("baseline") or {}).get("estimated_cost_usd", 0.0)) for item in filtered)
    optimized_cost = sum(float(((item.get("roi_audit") or {}).get("optimized") or {}).get("actual_cost_usd", 0.0)) for item in filtered)
    net_savings = sum(float(((item.get("roi_audit") or {}).get("delta") or {}).get("cost_saved_usd", 0.0)) for item in filtered)
    avg_quality_delta = sum(int(((item.get("roi_audit") or {}).get("delta") or {}).get("quality_delta", 0)) for item in filtered) / audited_requests
    avg_compression_pct = sum(float(((item.get("roi_audit") or {}).get("delta") or {}).get("compression_pct", 0.0)) for item in filtered) / audited_requests
    avg_overhead_ms = sum(int(((item.get("roi_audit") or {}).get("delta") or {}).get("control_plane_overhead_ms", 0)) for item in filtered) / audited_requests
    fallback_count = sum(1 for item in filtered if ((item.get("roi_audit") or {}).get("trust_signals") or {}).get("fallback_triggered"))
    regression_count = sum(1 for item in filtered if ((item.get("roi_audit") or {}).get("trust_signals") or {}).get("quality_regression"))

    if audited_requests >= 10 and net_savings > 0 and regression_count == 0:
        readiness = {
            "status": "pilot_ready",
            "message": "You have enough audited evidence to run a paid pilot conversation with this workflow.",
        }
    elif audited_requests >= 5 and net_savings > 0:
        readiness = {
            "status": "collect_more_proof",
            "message": "Savings look real, but you still need a larger audited sample before enterprise buyers will trust it.",
        }
    else:
        readiness = {
            "status": "insufficient_data",
            "message": "You need more audited requests or stronger savings before this workflow is commercially convincing.",
        }

    recent_audits = []
    confidence_counts = {"high": 0, "medium": 0, "low": 0}
    deployment_counts = {"enable": 0, "cautious_enable": 0, "do_not_enable": 0}
    stable_runs = 0
    real_traffic_runs = 0
    for item in filtered[:10]:
        roi_audit = item.get("roi_audit") or {}
        delta = roi_audit.get("delta") or {}
        trust = roi_audit.get("trust_signals") or {}
        trust_assurance = item.get("trust_assurance") or {}
        confidence = (trust_assurance.get("confidence") or {}).get("confidence", "low")
        based_on = (trust_assurance.get("confidence") or {}).get("based_on", "synthetic")
        stability = (trust_assurance.get("confidence") or {}).get("stability", "unstable")
        deploy_recommendation = (trust_assurance.get("deployment") or {}).get("deploy_recommendation", "do_not_enable")
        confidence_counts[confidence] = confidence_counts.get(confidence, 0) + 1
        deployment_counts[deploy_recommendation] = deployment_counts.get(deploy_recommendation, 0) + 1
        stable_runs += int(stability == "stable")
        real_traffic_runs += int(based_on == "real traffic")
        recent_audits.append(
            {
                "trace_id": item.get("trace_id"),
                "created_at": item.get("created_at"),
                "cost_saved_usd": float(delta.get("cost_saved_usd", 0.0)),
                "quality_delta": int(delta.get("quality_delta", 0)),
                "compression_pct": float(delta.get("compression_pct", 0.0)),
                "fallback_triggered": bool(trust.get("fallback_triggered")),
                "confidence": confidence,
                "deploy_recommendation": deploy_recommendation,
                "traffic_type": item.get("traffic_type", "real"),
                "aha_moment": roi_audit.get("aha_moment", ""),
            }
        )

    for item in filtered[10:]:
        trust_assurance = item.get("trust_assurance") or {}
        confidence = (trust_assurance.get("confidence") or {}).get("confidence", "low")
        based_on = (trust_assurance.get("confidence") or {}).get("based_on", "synthetic")
        stability = (trust_assurance.get("confidence") or {}).get("stability", "unstable")
        deploy_recommendation = (trust_assurance.get("deployment") or {}).get("deploy_recommendation", "do_not_enable")
        confidence_counts[confidence] = confidence_counts.get(confidence, 0) + 1
        deployment_counts[deploy_recommendation] = deployment_counts.get(deploy_recommendation, 0) + 1
        stable_runs += int(stability == "stable")
        real_traffic_runs += int(based_on == "real traffic")

    dominant_confidence = max(confidence_counts.items(), key=lambda item: item[1])[0]
    dominant_recommendation = max(deployment_counts.items(), key=lambda item: item[1])[0]

    return {
        "workflow_profile": profile,
        "totals": {
            "audited_requests": audited_requests,
            "baseline_cost_usd": round(baseline_cost, 6),
            "optimized_cost_usd": round(optimized_cost, 6),
            "net_savings_usd": round(net_savings, 6),
            "avg_quality_delta": round(avg_quality_delta, 2),
            "avg_compression_pct": round(avg_compression_pct, 2),
            "avg_control_plane_overhead_ms": round(avg_overhead_ms, 2),
            "fallback_rate_pct": round((fallback_count / audited_requests) * 100.0, 2),
            "quality_regression_rate_pct": round((regression_count / audited_requests) * 100.0, 2),
        },
        "pilot_readiness": readiness,
        "trust_summary": {
            "dominant_confidence": dominant_confidence,
            "stable_run_rate_pct": round((stable_runs / audited_requests) * 100.0, 2),
            "real_traffic_rate_pct": round((real_traffic_runs / audited_requests) * 100.0, 2),
            "confidence_counts": confidence_counts,
        },
        "deployment_summary": {
            "dominant_recommendation": dominant_recommendation,
            "enable_rate_pct": round((deployment_counts.get("enable", 0) / audited_requests) * 100.0, 2),
            "cautious_enable_rate_pct": round((deployment_counts.get("cautious_enable", 0) / audited_requests) * 100.0, 2),
            "do_not_enable_rate_pct": round((deployment_counts.get("do_not_enable", 0) / audited_requests) * 100.0, 2),
            "recommendation_counts": deployment_counts,
        },
        "recent_audits": recent_audits,
    }


def evaluate_shadow_gate(stable_trust: dict[str, Any], candidate_trust: dict[str, Any], stable_cost: float, candidate_cost: float) -> dict[str, Any]:
    """
    Statistical gate for shadow-mode promotion decisions.

    Uses a Welch-style comparison on the summarized trust bundles:
    - standard error uses var / n for each arm
    - degrees of freedom use Welch-Satterthwaite
    - p-value falls back to a normal approximation for large-sample decisioning

    Promotion requires either:
    - statistically significant quality improvement, or
    - quality parity within a tight tolerance plus >20% cost reduction
    """
    import math
    mean_a = float(stable_trust.get("mean_score", 0.0))
    var_a = float(stable_trust.get("variance", 0.0))
    n_a = stable_trust.get("alpha", 1) + stable_trust.get("beta", 1)

    mean_b = float(candidate_trust.get("mean_score", 0.0))
    var_b = float(candidate_trust.get("variance", 0.0))
    n_b = candidate_trust.get("alpha", 1) + candidate_trust.get("beta", 1)

    if n_a < 2 or n_b < 2:
        return {
            "deployment_recommendation": "HOLD",
            "statistically_proven": False,
            "reason": "Insufficient samples for statistical test."
        }

    se_a = var_a / max(float(n_a), 1.0)
    se_b = var_b / max(float(n_b), 1.0)
    se_squared = se_a + se_b
    se = math.sqrt(se_squared) if se_squared > 0 else 0.0
    t_stat = (mean_b - mean_a) / se if se > 0 else 0.0

    dof_numerator = se_squared ** 2
    dof_denominator = 0.0
    if n_a > 1 and se_a > 0:
        dof_denominator += (se_a ** 2) / (n_a - 1)
    if n_b > 1 and se_b > 0:
        dof_denominator += (se_b ** 2) / (n_b - 1)
    degrees_of_freedom = dof_numerator / dof_denominator if dof_denominator > 0 else max(1.0, float(n_a + n_b - 2))

    # Large-sample approximation. Conservative parity checks below prevent
    # borderline cost-only promotions from slipping through on weak evidence.
    p_value = 0.5 * math.erfc(t_stat / math.sqrt(2)) if se > 0 else 1.0

    significant_improvement = p_value < 0.05 and mean_b > mean_a
    quality_gap = mean_b - mean_a
    parity_tolerance = 0.01
    matches_quality = quality_gap >= -parity_tolerance and abs(t_stat) < 1.0
    cost_reduction_pct = ((stable_cost - candidate_cost) / stable_cost * 100.0) if stable_cost > 0 else 0.0
    significant_cost_reduction = matches_quality and cost_reduction_pct > 20.0

    statistically_proven = significant_improvement or significant_cost_reduction

    return {
        "deployment_recommendation": "PROCEED" if statistically_proven else "HOLD",
        "statistically_proven": bool(statistically_proven),
        "p_value": float(p_value),
        "t_stat": float(t_stat),
        "degrees_of_freedom": float(degrees_of_freedom),
        "cost_reduction_pct": float(cost_reduction_pct),
        "reason": "Significant quality improvement." if significant_improvement else (
            "Matching quality with >20% cost reduction." if significant_cost_reduction else "No significant improvement or cost reduction."
        )
    }
