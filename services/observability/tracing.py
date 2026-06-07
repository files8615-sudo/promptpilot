from opentelemetry import trace
from functools import wraps
import time

tracer = trace.get_tracer("ai.orchestrator.tracer")

def trace_provider_execution():
    """
    Decorator for tracing a specific provider execution block.
    Captures latency, token counts, and error status in the OTEL span.
    """
    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            provider_id = kwargs.get("provider_id", "unknown")
            model_id = kwargs.get("model_id", "unknown")
            
            with tracer.start_as_current_span(f"ProviderCall:{provider_id}") as span:
                span.set_attribute("ai.provider", provider_id)
                span.set_attribute("ai.model", model_id)
                
                start = time.monotonic()
                try:
                    result = await func(*args, **kwargs)
                    span.set_attribute("ai.success", True)
                    span.set_attribute("ai.latency_ms", (time.monotonic() - start) * 1000)
                    
                    if hasattr(result, "usage"):
                        span.set_attribute("ai.tokens_in", getattr(result.usage, "prompt_tokens", 0))
                        span.set_attribute("ai.tokens_out", getattr(result.usage, "completion_tokens", 0))
                        
                    return result
                except Exception as e:
                    span.set_attribute("ai.success", False)
                    span.set_attribute("error", True)
                    span.set_attribute("error.message", str(e))
                    span.record_exception(e)
                    raise
        return wrapper
    return decorator
