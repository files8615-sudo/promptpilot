"""
Request Executor -- AEE Orchestration Layer

Orchestrates the complete AEE workflow for a single request:
1. Classify complexity
2. Route via static + adaptive router
3. Check cost guardrail (may downgrade tier)
4. Compress prompt
5. Build structured prompt
6. Call LLM
7. Record usage + cost

Returns ExecutionResult with full trace + ROI metrics.
"""
from __future__ import annotations

import logging
import time
import asyncio
from dataclasses import dataclass, field
from typing import Optional
from uuid import uuid4

from services.trace_context import TraceEvent

logger = logging.getLogger(__name__)


@dataclass
class ExecutionResult:
    """Complete execution trace + result."""
    trace_id: str
    request_id: str
    user_id: Optional[str]
    
    # Routing layer
    complexity_score: float
    tier_selected: str
    model_selected: str
    provider_selected: str
    routing_reason: str
    
    # Cost layer
    estimated_cost_usd: float
    guardrail_action_reason: Optional[str]
    
    # Compression layer
    tokens_before_compression: int
    tokens_after_compression: int
    compression_pct: float
    
    # LLM layer
    tokens_in: int
    tokens_out: int
    actual_cost_usd: float
    latency_ms: int
    
    # ROI metrics
    roi_score: float
    cost_saved_usd: float
    
    # Result
    best_prompt: str
    compliance_report: dict
    
    # Full trace for observability
    trace_events: list[TraceEvent] = field(default_factory=list)


class RequestExecutor:
    """
    Orchestrates the full AEE workflow for a single request.
    
    Chains: classify -> route -> guardrail -> compress -> build -> call_llm -> record
    
    Usage:
        executor = RequestExecutor()
        result = await executor.execute(prompt_request, user_id, trace_id)
    """
    
    async def execute(
        self,
        prompt_request,  # PromptRequest schema
        user_id: Optional[str],
        trace_id: str,
    ) -> ExecutionResult:
        """
        Main entry point. Orchestrates all 7 phases of AEE workflow.
        Never raises -- always returns result with trace events.
        """
        from services.model_router import get_model_router
        from services.adaptive_router import get_adaptive_router
        from services.llm_cost_guardrail import get_cost_guardrail
        from services.prompt_compressor import get_compressor
        from services.prompt_builder import PromptBuilder
        from services.model_gateway import get_model_gateway
        from services.trace_context import TraceContext, get_trace_context
        
        request_id = getattr(prompt_request, "request_id", None) or str(uuid4())
        try:
            prompt_request.request_id = request_id
        except Exception:
            pass
        
        # Use TraceContext to set up trace storage
        trace_ctx = TraceContext(
            trace_id=trace_id,
            user_id=user_id,
        )
        
        result = ExecutionResult(
            trace_id=trace_id,
            request_id=request_id,
            user_id=user_id,
            complexity_score=0.0,
            tier_selected="cheap",
            model_selected="unknown",
            provider_selected="unknown",
            routing_reason="",
            estimated_cost_usd=0.0,
            guardrail_action_reason="",
            tokens_before_compression=0,
            tokens_after_compression=0,
            compression_pct=0.0,
            tokens_in=0,
            tokens_out=0,
            actual_cost_usd=0.0,
            latency_ms=0,
            roi_score=0.0,
            cost_saved_usd=0.0,
            best_prompt="",
            compliance_report={},
        )
        
        try:
            async with trace_ctx:
                # Phase 0: MultiLayerCache Lookup
                start = time.monotonic()
                org_id = getattr(prompt_request, "organization_id", None) or 0
                cache = None
                if not getattr(prompt_request, "bypass_cache", False):
                    from services.semantic_cache import get_multi_layer_cache
                    cache = get_multi_layer_cache()
                    hit = await cache.lookup(
                        prompt=prompt_request.raw_prompt,
                        user_id=user_id or "anon",
                        org_id=org_id,
                        mode=prompt_request.target_mode,
                    )
                    if hit:
                        result.best_prompt = hit.get("response", "")
                        result.latency_ms = int((time.monotonic() - start) * 1000)
                        
                        trace_ctx.emit_event(
                            phase="cache_lookup",
                            decision=f"hit ({hit.get('layer')})",
                            duration_ms=result.latency_ms,
                            data={"layer": hit.get("layer")}
                        )
                        # Fast-path return on cache hit
                        result.trace_events = trace_ctx.get_events()
                        return result

                # Phase 1: Classify complexity
                start = time.monotonic()
                router = get_model_router()
                complexity_score = await asyncio.to_thread(
                    router.classify_complexity,
                    prompt_request.raw_prompt,
                    prompt_request.target_mode
                )
                result.complexity_score = complexity_score
                trace_ctx.emit_event(
                    phase="classify",
                    decision=f"score={complexity_score:.2f}",
                    duration_ms=int((time.monotonic() - start) * 1000),
                    data={"complexity_score": complexity_score},
                )
                
                # Phase 2: Route with Economics
                start = time.monotonic()
                plan = getattr(prompt_request, "plan_code", "default")
                
                from services.profit_analytics import get_profit_analytics
                from services.routing_economics import UserEconomicContext, get_routing_economics
                from decimal import Decimal
                
                try:
                    analytics_data = await get_profit_analytics().get_user_economics(user_id or "anon", plan)
                except Exception:
                    analytics_data = {}
                    
                ctx = UserEconomicContext(
                    user_id=user_id or "anon",
                    plan_code=plan,
                    available_balance=Decimal("999.0"),  # Daily usage tracked in Phase 3
                    ltv_score=analytics_data.get("ltv_score", 0.5),
                    retention_prob=analytics_data.get("retention_prob", 0.5),
                    monthly_spend_usd=analytics_data.get("cost_usd", 0.0),
                    monthly_revenue_usd=analytics_data.get("revenue_usd", 0.0),
                    enforce_downgrade_pct=analytics_data.get("enforce_downgrade_pct", 0.0)
                )
                
                eco_engine = get_routing_economics()
                eco_route = await asyncio.to_thread(
                    eco_engine.route_with_economics,
                    raw_input=prompt_request.raw_prompt,
                    mode=prompt_request.target_mode,
                    ctx=ctx,
                    cache_hit_likely=False
                )
                
                result.tier_selected = eco_route.tier
                result.model_selected = eco_route.model
                result.provider_selected = eco_route.provider
                result.estimated_cost_usd = eco_route.estimated_cost_usd
                result.routing_reason = eco_route.routing_reason
                
                # Try adaptive adjustment
                adaptive = get_adaptive_router()
                adjusted_tier, _router_trace = await adaptive.adjust_tier(eco_route.tier)
                if adjusted_tier != eco_route.tier:
                    routing_decision = await asyncio.to_thread(
                        router.route_for_plan,
                        raw_input=prompt_request.raw_prompt,
                        plan_code=plan,
                        mode=prompt_request.target_mode,
                        force_tier=adjusted_tier,
                    )
                    result.tier_selected = adjusted_tier
                    result.model_selected = routing_decision.primary.model
                    result.provider_selected = routing_decision.primary.provider
                
                trace_ctx.emit_event(
                    phase="route",
                    decision=f"tier={result.tier_selected}, model={result.model_selected}",
                    duration_ms=int((time.monotonic() - start) * 1000),
                    data={
                        "tier": result.tier_selected,
                        "model": result.model_selected,
                        "provider": result.provider_selected,
                        "reason": result.routing_reason,
                    },
                )
                
                # Phase 3: Cost guardrail
                start = time.monotonic()
                guardrail = get_cost_guardrail()
                guardrail_action = await guardrail.check_and_plan(
                    user_id=user_id,
                    plan=plan,
                    estimated_cost_usd=result.estimated_cost_usd,
                )
                result.guardrail_action_reason = guardrail_action.reason
                
                if guardrail_action.downgrade_to_tier:
                    routing_decision = await asyncio.to_thread(
                        router.route_for_plan,
                        raw_input=prompt_request.raw_prompt,
                        plan_code=plan,
                        mode=prompt_request.target_mode,
                        force_tier=guardrail_action.downgrade_to_tier,
                    )
                    result.tier_selected = guardrail_action.downgrade_to_tier
                    result.model_selected = routing_decision.primary.model
                    result.provider_selected = routing_decision.primary.provider
                
                trace_ctx.emit_event(
                    phase="guardrail",
                    decision=f"action={guardrail_action.reason}",
                    duration_ms=int((time.monotonic() - start) * 1000),
                    data={"reason": guardrail_action.reason},
                )
                
                # Phase 4: Compress
                start = time.monotonic()
                compressor = get_compressor()
                raw_tokens = max(1, len((prompt_request.raw_prompt or "").strip()) // 4)
                result.tokens_before_compression = raw_tokens
                
                compressed_prompt = prompt_request.raw_prompt
                if getattr(prompt_request, "compression_enabled", True):
                    compressed_prompt = await asyncio.to_thread(
                        compressor.compress, prompt_request.raw_prompt
                    )
                    original_len = len(prompt_request.raw_prompt or "")
                    compressed_len = len(compressed_prompt or "")
                    reduction_pct = max(0.0, (1 - compressed_len / max(1, original_len)) * 100)
                    result.compression_pct = reduction_pct
                    result.tokens_after_compression = max(1, len(compressed_prompt.strip()) // 4)
                else:
                    result.tokens_after_compression = raw_tokens
                    result.compression_pct = 0.0
                
                result.roi_score = (result.tokens_before_compression - result.tokens_after_compression) / max(result.tokens_before_compression, 1)
                
                trace_ctx.emit_event(
                    phase="compress",
                    decision=f"reduction={result.compression_pct:.1f}%",
                    duration_ms=int((time.monotonic() - start) * 1000),
                    data={
                        "tokens_before": result.tokens_before_compression,
                        "tokens_after": result.tokens_after_compression,
                    },
                )
                
                # Phase 5: Build
                start = time.monotonic()
                builder = PromptBuilder()
                built_prompt = await asyncio.to_thread(
                    builder.build,
                    raw_input=compressed_prompt,
                    mode=prompt_request.target_mode,
                    domain=getattr(prompt_request, "domain", None),
                    audience=getattr(prompt_request, "audience", None),
                )
                
                trace_ctx.emit_event(
                    phase="build",
                    decision=f"mode={built_prompt.mode}",
                    duration_ms=int((time.monotonic() - start) * 1000),
                    data={"mode": built_prompt.mode},
                )
                
                # Phase 6: Call LLM
                start = time.monotonic()
                model_gateway = get_model_gateway()
                
                try:
                    llm_response = await model_gateway.call(
                        {
                            "messages": [
                                {"role": "system", "content": built_prompt.system},
                                {"role": "user", "content": built_prompt.user},
                            ],
                            "model": result.model_selected,
                            "provider": result.provider_selected,
                            "max_tokens": getattr(prompt_request, "token_cap", 1200),
                            "temperature": 0.7,
                            "timeout_seconds": 30.0,
                            "max_retries": 1,
                        }
                    )
                    
                    result.best_prompt = llm_response.content
                    result.tokens_in = llm_response.usage.prompt_tokens
                    result.tokens_out = llm_response.usage.completion_tokens
                    result.actual_cost_usd = float(llm_response.cost.get("cost_usd") or 0.0)
                    result.latency_ms = int(llm_response.latency_ms)
                    result.provider_selected = llm_response.provider
                    result.model_selected = llm_response.model
                    
                    # Calculate cost saved
                    from services.costing import compute_cost_usd
                    uncompressed_cost = compute_cost_usd(
                        result.model_selected,
                        result.tokens_before_compression,
                        result.tokens_out
                    )
                    result.cost_saved_usd = max(0.0, uncompressed_cost - result.actual_cost_usd)
                    
                    trace_ctx.emit_event(
                        phase="call_llm",
                        decision=f"model={result.model_selected}, cost=${result.actual_cost_usd:.6f}",
                        duration_ms=result.latency_ms,
                        data={
                            "model": result.model_selected,
                            "tokens_in": result.tokens_in,
                            "tokens_out": result.tokens_out,
                            "cost_usd": result.actual_cost_usd,
                        },
                    )
                except Exception as exc:
                    logger.warning("LLM call failed: %s", exc)
                    result.best_prompt = ""
                    trace_ctx.emit_event(
                        phase="call_llm",
                        decision=f"failed: {str(exc)[:50]}",
                        duration_ms=int((time.monotonic() - start) * 1000),
                        data={"error": str(exc)},
                    )
                
                # Phase 6.5: Store in MultiLayerCache
                if cache and result.best_prompt and not getattr(prompt_request, "bypass_cache", False):
                    try:
                        await cache.store(
                            prompt=prompt_request.raw_prompt,
                            response=result.best_prompt,
                            user_id=user_id or "anon",
                            org_id=org_id,
                            mode=prompt_request.target_mode,
                            task_type="general",
                            output_format=getattr(prompt_request, "output_format", "")
                        )
                    except Exception as exc:
                        logger.warning("Failed to store in semantic cache: %s", exc)
                
                # Phase 7: Record
                start = time.monotonic()
                if user_id and result.actual_cost_usd > 0:
                    try:
                        await guardrail.record_actual_cost(user_id, result.actual_cost_usd)
                        await adaptive.record_outcome(
                            tier=result.tier_selected,
                            outcome="success",
                            latency_ms=result.latency_ms,
                        )
                    except Exception as exc:
                        logger.warning("Failed to record cost: %s", exc)
                
                trace_ctx.emit_event(
                    phase="record",
                    decision=f"recorded cost=${result.actual_cost_usd:.6f}",
                    duration_ms=int((time.monotonic() - start) * 1000),
                    data={"cost_usd": result.actual_cost_usd},
                )
                
                # Collect trace events
                result.trace_events = trace_ctx.get_events()
            
            logger.info(
                "Request execution complete | trace_id=%s | tier=%s | "
                "tokens %d->%d (-%.1f%%) | cost=$%.6f",
                trace_id, result.tier_selected,
                result.tokens_before_compression, result.tokens_after_compression,
                result.compression_pct, result.actual_cost_usd,
            )
            
            return result
            
        except Exception as exc:
            logger.exception("RequestExecutor.execute failed: %s", exc)
            return result


def get_request_executor() -> RequestExecutor:
    """Get or create RequestExecutor singleton."""
    # Return new instance each time (lightweight)
    return RequestExecutor()
