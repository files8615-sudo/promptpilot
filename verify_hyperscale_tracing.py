import sys
import asyncio
from unittest.mock import patch, MagicMock

# Force our telemetry to use a mock exporter so we can inspect the spans
import telemetry
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

memory_exporter = InMemorySpanExporter()
telemetry.setup_otel = MagicMock() # Don't run the default setup
telemetry._otel_available = True
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider

# Setup a real OTEL provider but pointing to memory exporter
provider = TracerProvider(resource=Resource.create({"service.name": "test_verification"}))
provider.add_span_processor(SimpleSpanProcessor(memory_exporter))
trace.set_tracer_provider(provider)
telemetry._tracer = trace.get_tracer("test_verification")

# Import the instrumented code
import llm_worker
from llm_worker import default_job_handler

async def main():
    # 1. API Gateway generates initial context and injects headers
    headers = {}
    with telemetry.start_span("api.gateway.receive", tenant_id="TENANT-X99") as api_span:
        api_span.set_attribute("request_id", "req-1234")
        telemetry.inject_context(headers)
    
    print(f"Propagated Headers to Kafka: {headers}")

    # 2. Mock payload for Worker
    payload = {
        "request_id": "req-1234",
        "tenant_id": "TENANT-X99",
        "trace_headers": headers,
        "messages": [{"role": "user", "content": "Hello"}],
        "model": "gpt-4"
    }

    # 3. We mock the Redis queue and Provider execute so we don't need real keys
    with patch('llm_worker.get_queue_redis_client', return_value=MagicMock()):
        import llm_worker
        
        # Setup a fake provider that just returns some content
        class FakeProvider:
            provider_name = 'glm'
            async def generate(self, *args, **kwargs):
                with telemetry.start_span("provider.glm.invoke", model="z-ai/glm-5.1") as span:
                    span.set_attribute("provider_latency_ms", 150)
                    class Result:
                        content = "MOCKED OUTPUT"
                        provider = "glm"
                        model = "z-ai/glm-5.1"
                    return Result()
        
        class MockProviderFactory:
            def __init__(self, *args, **kwargs):
                pass
            def list_providers(self):
                return [FakeProvider()]
            def get_provider(self, name):
                return FakeProvider()
                
        with patch.object(llm_worker, 'ProviderFactory', MockProviderFactory):
            # 4. Trigger the worker handler
            await default_job_handler(payload)
            
    # 5. Assert the traces
    spans = memory_exporter.get_finished_spans()
    span_names = [span.name for span in spans]
    
    print("\\n--- TRACE LINEAGE DETECTED ---")
    for span in spans:
        print(f"Span: {span.name} | Attributes: {span.attributes}")

    assert "api.gateway.receive" in span_names
    assert "worker.job.process" in span_names
    assert "provider.glm.invoke" in span_names
    
    # Check parent-child relationship
    api_span = next(s for s in spans if s.name == "api.gateway.receive")
    worker_span = next(s for s in spans if s.name == "worker.job.process")
    provider_span = next(s for s in spans if s.name == "provider.glm.invoke")
    
    assert worker_span.parent.span_id == api_span.context.span_id, "Worker span is not a child of API span (Distributed Trace failed!)"
    
    print("\\n[SUCCESS] W3C Trace Context propagation is working correctly across boundaries!")

if __name__ == "__main__":
    asyncio.run(main())
