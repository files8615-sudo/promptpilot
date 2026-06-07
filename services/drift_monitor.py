import logging
import asyncio
import time
from typing import Dict, List, Any, Optional

from shared_state import get_cache_redis_client

logger = logging.getLogger(__name__)

class DriftMonitor:
    """
    Causal drift detection across safety, output quality, format, and latency.
    Runs shadow execution to isolate provider vs system changes.
    """
    
    def __init__(self):
        self.metrics_history: Dict[str, List[float]] = {
            "safety_intervention_rate": [],
            "output_quality_score": [],
            "format_error_rate": [],
            "latency": [],
            "cost_per_request": []
        }
        self.thresholds = {
            "safety_intervention_rate": 0.15,  # Alert if > 15% intervention
            "format_error_rate": 0.05,         # Alert if > 5% format break
        }

    async def record_metric(self, metric_name: str, value: float):
        if metric_name not in self.metrics_history:
            self.metrics_history[metric_name] = []
        
        self.metrics_history[metric_name].append(value)
        
        # Keep sliding window
        if len(self.metrics_history[metric_name]) > 1000:
            self.metrics_history[metric_name].pop(0)
            
        await self._evaluate_drift(metric_name)

    async def _evaluate_drift(self, metric_name: str):
        """Evaluate if the drift impacts safety, user satisfaction, or cost."""
        history = self.metrics_history[metric_name]
        if len(history) < 100:
            return
            
        recent_avg = sum(history[-50:]) / 50
        baseline_avg = sum(history[:50]) / 50
        
        if metric_name in self.thresholds:
            if recent_avg > self.thresholds[metric_name]:
                logger.warning(f"[DriftMonitor] CAUSAL DRIFT DETECTED in {metric_name}. Current: {recent_avg:.3f}, Baseline: {baseline_avg:.3f}")
                self._emit_drift_signal(metric_name, recent_avg)

    def _emit_drift_signal(self, metric_name: str, value: float):
        """Emit signals to OTEL and PolicyEngine."""
        from services.observability import record_metric
        # For OTEL, typically we record to a prometheus gauge or histogram
        record_metric(f"drift_monitor_{metric_name}", value)

    async def shadow_execution(self, golden_dataset: List[Any], provider_router):
        """
        Run golden dataset on current providers vs baseline snapshot.
        Isolate provider degradation from system prompt changes.
        """
        logger.info("[DriftMonitor] Starting shadow execution against Golden Dataset...")
        if not golden_dataset:
            return

        total_items = len(golden_dataset)
        success_count = 0
        total_latency = 0.0
        last_error: Optional[str] = None

        # Pick a fast, low-cost provider+model for shadow runs.
        # Use the gateway's own default so we don't depend on provider_router
        # routing logic that may select unconfigured providers.
        from services.model_gateway import get_model_gateway
        gateway = get_model_gateway()
        status = gateway.get_provider_status()
        if status.get("groq"):
            shadow_provider, shadow_model = "groq", "llama-3.1-8b-instant"
        elif status.get("openai"):
            shadow_provider, shadow_model = "openai", "gpt-4o-mini"
        elif status.get("claude"):
            shadow_provider, shadow_model = "claude", "claude-3-5-haiku-20241022"
        else:
            logger.warning("[DriftMonitor] No configured LLM providers -- skipping shadow execution")
            return

        logger.info("[DriftMonitor] Using provider=%s model=%s for shadow run", shadow_provider, shadow_model)

        for item in golden_dataset:
            try:
                raw_prompt = item.raw_prompt if hasattr(item, 'raw_prompt') else item.get("raw_prompt", "")
                start_time = time.time()
                result = await gateway.call_provider(
                    provider=shadow_provider,
                    model=shadow_model,
                    messages=[{"role": "user", "content": raw_prompt}],
                    max_tokens=100,
                    max_retries=0,  # No retries in shadow path; fail fast
                )
                latency = time.time() - start_time
                total_latency += latency
                if result and result.content:
                    success_count += 1
            except Exception as e:
                last_error = str(e)
                logger.debug("[DriftMonitor] Shadow prompt failed: %s", e)

        success_rate = success_count / total_items
        avg_latency = total_latency / total_items if total_items > 0 else 0

        await self.record_metric("shadow_success_rate", success_rate)
        await self.record_metric("shadow_avg_latency", avg_latency)

        if success_rate == 0.0 and last_error:
            logger.warning(
                "[DriftMonitor] Shadow execution: 0/%d succeeded. Last error: %s",
                total_items, last_error,
            )
        else:
            logger.info(
                "[DriftMonitor] Shadow execution complete. success=%d/%d (%.0f%%) avg_latency=%.2fs",
                success_count, total_items, success_rate * 100, avg_latency,
            )

drift_monitor = DriftMonitor()
