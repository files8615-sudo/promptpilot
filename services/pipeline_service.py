from __future__ import annotations

import time
import os
import logging
from dataclasses import asdict
from typing import Any

from domain.models import PromptRequest
from services.analyzer_service import AnalyzerService
from services.semantic_cache import get_semantic_cache
from services.token_budget import get_token_budget_gate
from services.prompt_compressor import get_compressor
from services.token_counter import count_tokens
from telemetry import start_span
from services.costing import build_cost_breakdown
from services.evaluator_service import EvaluatorService
from services.generator_service import GeneratorService
from services.optimizer_service import OptimizerService
from services.observability import pipeline_trace_sample_rate, sampled_payload, should_sample


logger = logging.getLogger(__name__)

# ── v2.5.0: Complexity levels for coherence validation ────────
_COMPLEXITY_RANK = {"basic": 1, "intermediate": 2, "advanced": 3, "expert": 4}

# ── v2.5.0: Coherence thresholds ─────────────────────────────
_COHERENCE_MAX_COMPRESSION_FOR_HIGH = float(os.getenv("COHERENCE_MAX_COMPRESSION_HIGH", "0.25"))
_COHERENCE_MAX_COMPRESSION_FOR_EXPERT = float(os.getenv("COHERENCE_MAX_COMPRESSION_EXPERT", "0.15"))


class PromptPipelineService:
    """Stateless service graph orchestrator for prompt processing."""

    def __init__(self):
        self.analyzer_service = AnalyzerService()
        self.generator_service = GeneratorService()
        self.evaluator_service = EvaluatorService()
        self.optimizer_service = OptimizerService()

    async def execute(self, request: PromptRequest, load_tier: str = "normal") -> dict[str, Any]:
        trace_enabled = should_sample(pipeline_trace_sample_rate())
        request_payload = asdict(request)
        request_payload["target_mode"] = request.target_mode or "auto"

        # v2.5.0: Initialize decision trace (populated throughout pipeline)
        decision_trace: dict[str, Any] = {
            "model_selected": request.model_name,
            "router_applied": False,
            "router_reason": "none",
            "cache_hit": False,
            "similarity": 0.0,
            "intent_match": False,
            "compression_ratio": 0.0,
            "budget_action": "none",
            "fallback_used": False,
            "confidence_score": 0.0,
            "task_complexity": "unknown",
            "coherence_action": None,
        }

        t0 = time.perf_counter()
        stage_start = time.perf_counter()
        _analysis_result = self.analyzer_service.analyze(request)
        import inspect as _inspect
        analysis = await _analysis_result if _inspect.isawaitable(_analysis_result) else _analysis_result
        mode = (request.target_mode or "auto").strip().lower()
        if mode == "auto":
            mode = {
                "basic": "fast",
                "intermediate": "pro",
                "advanced": "architect",
                "expert": "architect",
            }.get(analysis.complexity_level, "pro")
        analyze_ms = (time.perf_counter() - stage_start) * 1000.0

        decision_trace["task_complexity"] = analysis.complexity_level

        # ── v2.5.0: Margin-Aware Routing Economics Engine ──
        router_trace = {}
        try:
            from services.routing_optimization.routing_engine import RoutingEconomicsEngine
            from services.routing_optimization.provider_scorecard import ProviderScorecard
            from shared_state import get_cache_redis_client, redis_call
            
            redis_client = get_cache_redis_client()
            if redis_client:
                scorecard = ProviderScorecard(redis_client)
                engine = RoutingEconomicsEngine(scorecard)
                
                # Resolve tier
                tier_map = {"fast": "fast", "pro": "pro", "architect": "premium", "expert": "premium"}
                route_tier = tier_map.get(mode, "fast")
                requires_high_quality = analysis.complexity_level in {"advanced", "expert"}
                
                # Fetch wallet balance
                subject = str(request.organization_id) if request.organization_id else "default"
                spent_raw = await redis_call(
                    "cache",
                    lambda: redis_client.get(f"budget_usd:{subject}"),
                    timeout_seconds=0.3,
                    fallback="0",
                )
                spent = float(spent_raw or 0.0)
                budget_limit = float(os.getenv("BUDGET_LIMIT_USD", "5.00"))
                wallet_balance_usd = max(0.0, budget_limit - spent)
                
                # Get optimal route
                route_decision = await engine.get_optimal_route(
                    tier=route_tier,
                    wallet_balance_usd=wallet_balance_usd,
                    requires_high_quality=requires_high_quality
                )
                
                # Apply decision to request
                request.model_provider = route_decision.primary_provider
                request.model_name = route_decision.primary_model
                
                # Populate trace data
                router_trace["router_applied"] = True
                router_trace["reason"] = route_decision.reasoning
                router_trace["is_speculative"] = route_decision.is_speculative
                router_trace["estimated_margin_pct"] = route_decision.estimated_margin_pct
                router_trace["confidence"] = 1.0
                
                # Store fallback info on request if speculative
                if route_decision.is_speculative:
                    request.fallback_provider = route_decision.fallback_provider
                    request.fallback_model = route_decision.fallback_model
                
                decision_trace["router_applied"] = True
                decision_trace["router_reason"] = route_decision.reasoning
                decision_trace["confidence_score"] = 1.0
                
                logger.info("pipeline: Margin-Aware Route selected: %s/%s (margin: %.2f%%, spec: %s)", 
                            route_decision.primary_provider, route_decision.primary_model,
                            route_decision.estimated_margin_pct, route_decision.is_speculative)
        except Exception as exc:
            logger.debug("pipeline: adaptive routing unavailable: %s", exc)

        # ── Budget evaluation ──
        if not locals().get("budget_gate"):
            budget_gate = get_token_budget_gate()
        if not locals().get("plan"):
            plan = getattr(request, "plan", "starter")
        budget_decision = budget_gate.evaluate(request.raw_prompt, mode, plan)
        
        if budget_decision.get("action") == "reject":
            from fastapi import HTTPException
            raise HTTPException(status_code=402, detail="cost_budget_exceeded")
            
        budget_suppression_active = False

        if budget_decision.get("action") == "downgrade_mode":
            # v2.5.0: Budget-aware adaptive compression -- not binary
            complexity_rank = _COMPLEXITY_RANK.get(analysis.complexity_level, 2)

            if budget_decision.get("budget_usage_pct", 0) > 0.90:
                if complexity_rank <= 1:
                    # Low complexity: allow full downgrade
                    mode = budget_decision.get("recommended_mode", mode)
                    budget_suppression_active = True
                    decision_trace["budget_action"] = "downgrade_low_complexity"
                else:
                    # High complexity: moderate compression only, no model downgrade
                    budget_suppression_active = True
                    decision_trace["budget_action"] = "moderate_compression"
            else:
                mode = budget_decision.get("recommended_mode", mode)
                budget_suppression_active = True
                decision_trace["budget_action"] = "downgrade_mode"

        # v2.5.0: Preserve original prompt for cache key consistency
        original_prompt = request.raw_prompt
        # v2.4.0 FIX-1C: Plan-scoped cache namespace
        plan_scope = f"{plan}:{mode}"
        prompt_to_use = request.raw_prompt

        if budget_decision.get("compress_first"):
            budget_suppression_active = True
            with start_span("budget_suppression_rate"):
                compressor = get_compressor()
                # v2.5.0: For high-complexity, use moderate compression (not aggressive)
                complexity_rank = _COMPLEXITY_RANK.get(analysis.complexity_level, 2)
                if complexity_rank >= 3 and decision_trace["budget_action"] == "moderate_compression":
                    # Reduce target but don't aggressively compress
                    compressed_text = compressor.compress(
                        prompt_to_use,
                        golden_keywords=analysis.golden_keywords,
                    )
                    
                    # Compute reduction percentage manually
                    reduction_pct = 0.0
                    if len(prompt_to_use) > 0:
                        reduction_pct = (1 - len(compressed_text) / len(prompt_to_use)) * 100
                        
                    # Cap compression at 25% for advanced, 15% for expert
                    max_reduction = _COHERENCE_MAX_COMPRESSION_FOR_HIGH if complexity_rank == 3 else _COHERENCE_MAX_COMPRESSION_FOR_EXPERT
                    if reduction_pct > max_reduction * 100:
                        # Too aggressive -- use original
                        logger.info("pipeline: capping compression at %.0f%% for complexity=%s",
                                    max_reduction * 100, analysis.complexity_level)
                    else:
                        prompt_to_use = compressed_text
                else:
                    prompt_to_use = compressor.compress(prompt_to_use, analysis.golden_keywords)
                # Overwrite raw_prompt internally so downstream services use compressed text
                request.raw_prompt = prompt_to_use

        # ── v2.5.0: Semantic Cache Lookup (with intent matching) ──
        if not request.bypass_cache:
            sem_cache = get_semantic_cache()
            # v2.4.0: Always use ORIGINAL (uncompressed) prompt as cache key
            cached, needs_reval = await sem_cache.lookup_with_age_check(
                prompt=original_prompt,
                mode=plan_scope,
                org_id=request.organization_id,
                task_type=analysis.task_type,
                output_format=analysis.output_format,
            )
            if cached:
                decision_trace["cache_hit"] = True
                decision_trace["similarity"] = cached.get("similarity", 0.0)
                decision_trace["intent_match"] = cached.get("intent_match", True)

                # Emit metrics
                try:
                    from metrics import record_decision_trace, SEM_CACHE_HITS
                    SEM_CACHE_HITS.labels(mode=mode, plan_tier=plan).inc()
                    record_decision_trace(decision_trace)
                except Exception:
                    pass

                if needs_reval:
                    logger.info("pipeline: stale cache hit, revalidation recommended")
                    # v2.4.0 FIX-2E: Enqueue background revalidation
                    try:
                        from services.queue_client import get_queue_client
                        import json as _json
                        qc = get_queue_client()
                        await qc.push(
                            "v2:revalidation",
                            _json.dumps({
                                "task": "revalidate_cache",
                                "prompt": original_prompt,
                                "mode": plan_scope,
                                "org_id": request.organization_id,
                            })
                        )
                    except Exception as reval_exc:
                        logger.debug("pipeline: failed to enqueue revalidation: %s", reval_exc)

                # Inject decision trace into cached response
                if isinstance(cached.get("response"), dict):
                    cached["response"]["decision_trace"] = decision_trace
                return cached

        # Cache miss -- record
        try:
            from metrics import SEM_CACHE_MISSES
            SEM_CACHE_MISSES.labels(mode=mode, plan_tier=plan).inc()
        except Exception:
            pass

        stage_start = time.perf_counter()
        iterations = self.optimizer_service.resolve_iterations(request, load_tier, analysis.complexity_level)
        pre_prompt = self.generator_service.generate(request, analysis)
        pre_scorecards = self.evaluator_service.score_bundle(pre_prompt, [], analysis, request)
        pre_score = pre_scorecards[0].total_score if pre_scorecards else 0
        quality_gate = int(os.getenv("QUALITY_GATE_MIN_SCORE", "7"))

        force_optimization = pre_score < quality_gate
        if force_optimization and iterations <= 0:
            # Preserve quality: never skip optimization entirely when gate fails.
            iterations = 1

        optimization_data: dict[str, Any] = {}
        # v2.4.0 FIX-1E: Skip optimizer when pre_score is already perfect
        if pre_score >= 10 and not force_optimization:
            best_prompt = pre_prompt
            optimization_data = {"skipped": "pre_score_perfect", "pre_score": pre_score}
        elif (request.enable_optimization or force_optimization) and iterations > 0:
            optimization_data = await self.optimizer_service.optimize(request, iterations)
            best_prompt = optimization_data.get("improved_prompt") or self.generator_service.generate(request, analysis)
        else:
            best_prompt = pre_prompt
        optimize_ms = (time.perf_counter() - stage_start) * 1000.0

        # Under overload, keep generation compact but deterministic (no extra LLM calls).
        if load_tier == "overloaded" and hasattr(self.generator_service, "simplify_for_overload"):
            best_prompt = self.generator_service.simplify_for_overload(best_prompt)

        stage_start = time.perf_counter()
        variants = self.generator_service.variants(best_prompt, request, analysis) if request.ab_test_enabled else []
        compliance = self.evaluator_service.mode_compliance(mode, best_prompt)
        scorecards = self.evaluator_service.score_bundle(best_prompt, variants, analysis, request)
        predictability = self.evaluator_service.predictability(best_prompt, analysis, compliance)

        avg_score = round(sum(s.total_score for s in scorecards) / max(1, len(scorecards))) if scorecards else 0
        quality_threshold_passed = avg_score >= quality_gate

        # If optimization made quality worse than baseline, revert to baseline output.
        if (request.enable_optimization or force_optimization) and avg_score < pre_score:
            best_prompt = pre_prompt
            variants = self.generator_service.variants(best_prompt, request, analysis) if request.ab_test_enabled else []
            compliance = self.evaluator_service.mode_compliance(mode, best_prompt)
            scorecards = pre_scorecards
            predictability = self.evaluator_service.predictability(best_prompt, analysis, compliance)
            avg_score = round(sum(s.total_score for s in scorecards) / max(1, len(scorecards))) if scorecards else 0
            quality_threshold_passed = avg_score >= quality_gate
        evaluate_ms = (time.perf_counter() - stage_start) * 1000.0

        # ── v2.5.0: Execution Coherence Validator ──────────────────
        # Prevent cascading degradation: if compression + downgrade + high complexity -> adjust
        coherence_action = self._validate_coherence(
            compression_pct=budget_decision.get("compression_pct", 0.0),
            model_downgraded=decision_trace.get("router_applied", False) and decision_trace.get("router_reason") in ("budget_downgrade_low_complexity", "latency"),
            task_complexity=analysis.complexity_level,
            budget_suppression=budget_suppression_active,
            quality_score=avg_score,
            quality_gate=quality_gate,
        )
        if coherence_action:
            decision_trace["coherence_action"] = coherence_action
            if coherence_action == "reduce_compression":
                # Revert to original prompt (undo compression)
                request.raw_prompt = original_prompt
                best_prompt = pre_prompt
                logger.info("pipeline: coherence validator reverted compression")
            elif coherence_action == "upgrade_model":
                # Would require re-routing -- log for now
                logger.info("pipeline: coherence validator recommends model upgrade")

        stage_start = time.perf_counter()
        # v2.4.0 FIX-1D: Use unified token counter instead of len//4
        token_in = count_tokens(request.raw_prompt or "")
        token_out = count_tokens(best_prompt or "")
        cost_estimate = build_cost_breakdown(
            scope="pipeline",
            provider=request.model_provider or "groq",
            model=request.model_name or "llama-3.1-8b-instant",
            prompt_tokens=token_in,
            completion_tokens=token_out,
        )

        # Compute compression ratio
        compression_ratio = round(((token_in - token_out) / max(token_in, 1)), 4)
        decision_trace["compression_ratio"] = compression_ratio
        decision_trace["model_selected"] = request.model_name

        # ── v2.5.0: Emit correlated metrics ──
        try:
            from metrics import (
                record_decision_trace, update_quality_budget_ratio,
                COMPRESSION_RATIO_HISTOGRAM, QUALITY_GATE_FAILURES,
                BUDGET_SUPPRESSIONS,
            )
            record_decision_trace(decision_trace)
            update_quality_budget_ratio(float(avg_score))
            COMPRESSION_RATIO_HISTOGRAM.labels(mode=mode).observe(compression_ratio)
            if not quality_threshold_passed:
                QUALITY_GATE_FAILURES.labels(mode=mode).inc()
            if budget_suppression_active:
                BUDGET_SUPPRESSIONS.labels(
                    action=decision_trace.get("budget_action", "unknown"),
                    plan=plan,
                ).inc()
        except Exception:
            pass

        result = {
            "execution_mode": f"async_{mode}",
            "raw_prompt": request.raw_prompt,
            "workflow_profile": {
                "id": getattr(request, "workflow_profile", "general") or "general",
            },
            "deployment_mode": getattr(request, "deployment_mode", "optimized") or "optimized",
            "analysis": asdict(analysis),
            "best_prompt": best_prompt,
            "variants": [asdict(v) for v in variants],
            "scorecards": [asdict(s) for s in scorecards],
            "optimization_data": optimization_data,
            "debugger_report": {
                "mode": mode,
                "iterations": iterations,
                "load_tier": load_tier,
                "quality_gate_min_score": quality_gate,
                "quality_gate_forced": force_optimization,
                "pre_score": pre_score,
                "quality_threshold_passed": quality_threshold_passed,
            },
            "cost_estimate": {
                "estimated_input_tokens": token_in,
                "estimated_output_tokens": token_out,
                "service_usage": cost_estimate,
                "budget_suppression_active": budget_suppression_active,
            },
            "model_info": {
                "provider": request.model_provider,
                "model": request.model_name,
                "compare_models": request.compare_models,
            },
            "ab_test": {},
            "scoring_engine": {
                "total_score": avg_score,
            },
            "ai_evaluation": {},
            "compression_report": {
                "enabled": bool(request.compression_enabled),
                "target_reduction_pct": float(request.target_reduction_pct or 0),
                "tokens_before": token_in,
                "tokens_after": token_out,
                "reduction_pct": round(((token_in - token_out) / max(token_in, 1)) * 100.0, 2),
            },
            "auto_fix_report": {
                "enabled": bool(request.auto_fix_mode),
                "attempts": 0,
                "final_compliance_score": compliance.get("compliance_score", 0),
            },
            "predictability_report": predictability,
            "mode_compliance": {
                "mode_selected": request.target_mode,
                "mode_effective": mode,
                "compliance_passed": compliance.get("compliance_passed", False),
                "failed_rules": compliance.get("failed_rules", []),
                "compliance_score": compliance.get("compliance_score", 0),
            },
            "timings": {
                "analyze_ms": analyze_ms,
                "optimize_ms": optimize_ms,
                "evaluate_ms": evaluate_ms,
                "finalize_ms": (time.perf_counter() - stage_start) * 1000.0,
                "total_ms": (time.perf_counter() - t0) * 1000.0,
            },
            # v2.5.0: Decision trace for full explainability
            "decision_trace": decision_trace,
        }

        if trace_enabled:
            logger.info(
                "pipeline_trace",
                extra={
                    "trace": sampled_payload(
                        {
                            "mode": mode,
                            "complexity": analysis.complexity_level,
                            "iterations": iterations,
                            "load_tier": load_tier,
                            "pre_score": pre_score,
                            "quality_gate_forced": force_optimization,
                            "timings": result.get("timings", {}),
                            "cost": (result.get("cost_estimate") or {}).get("service_usage", {}),
                            "decision_trace": decision_trace,
                        }
                    )
                },
            )

        if not request.bypass_cache:
            sem_cache = get_semantic_cache()
            # v2.4.0: Store with ORIGINAL (uncompressed) prompt as key, plan-scoped
            await sem_cache.store(
                prompt=original_prompt,
                response=result,
                mode=plan_scope,
                org_id=request.organization_id,
                task_type=analysis.task_type,
                output_format=analysis.output_format,
            )

        return result

    @staticmethod
    def _validate_coherence(
        compression_pct: float,
        model_downgraded: bool,
        task_complexity: str,
        budget_suppression: bool,
        quality_score: float,
        quality_gate: int,
    ) -> str | None:
        """
        v2.5.0 -- Execution Coherence Validator.

        Detects cascading degradation:
        IF compression > threshold AND model downgraded AND task complexity high
        THEN adjust (reduce compression OR upgrade model).

        Returns action string or None if no correction needed.
        """
        complexity_rank = _COMPLEXITY_RANK.get(task_complexity, 2)

        # No concern for low-complexity tasks
        if complexity_rank <= 1:
            return None

        # Check for cascading degradation pattern
        high_compression = compression_pct > (_COHERENCE_MAX_COMPRESSION_FOR_HIGH * 100 if complexity_rank == 3
                                              else _COHERENCE_MAX_COMPRESSION_FOR_EXPERT * 100 if complexity_rank >= 4
                                              else 50.0)

        cascading = high_compression and model_downgraded and complexity_rank >= 3

        if cascading:
            # Quality already below gate -- reduce compression
            if quality_score < quality_gate:
                try:
                    from metrics import COHERENCE_BLOCKED
                    COHERENCE_BLOCKED.inc()
                except Exception:
                    pass
                return "reduce_compression"
            # Quality ok but degradation risk -- warn and recommend upgrade
            return "upgrade_model"

        # Non-cascading but quality failing with budget suppression
        if budget_suppression and quality_score < quality_gate and complexity_rank >= 3:
            return "reduce_compression"

        return None
