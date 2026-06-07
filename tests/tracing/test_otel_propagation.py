import pytest
from services.observability.tracing import trace_provider_execution
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.sdk.trace.export import SimpleSpanProcessor

@pytest.fixture
def otel_setup():
    provider = TracerProvider()
    exporter = InMemorySpanExporter()
    processor = SimpleSpanProcessor(exporter)
    provider.add_span_processor(processor)
    trace.set_tracer_provider(provider)
    return exporter

@pytest.mark.asyncio
async def test_trace_provider_execution_captures_attributes(otel_setup):
    
    @trace_provider_execution()
    async def mock_provider_call(provider_id="openai", model_id="gpt-4"):
        class MockResult:
            class Usage:
                prompt_tokens = 10
                completion_tokens = 20
            usage = Usage()
        return MockResult()
        
    await mock_provider_call(provider_id="openai", model_id="gpt-4")
    
    spans = otel_setup.get_finished_spans()
    assert len(spans) == 1
    
    span = spans[0]
    assert span.name == "ProviderCall:openai"
    assert span.attributes["ai.provider"] == "openai"
    assert span.attributes["ai.tokens_in"] == 10
    assert span.attributes["ai.success"] == True
