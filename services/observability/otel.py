import logging
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.semconv.resource import ResourceAttributes
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from fastapi import FastAPI

logger = logging.getLogger(__name__)

def setup_otel(app: FastAPI, service_name: str = "ai-orchestrator", endpoint: str = "http://localhost:4317"):
    """
    Configure global OpenTelemetry tracer provider with OTLP exporter to Tempo/Jaeger.
    """
    resource = Resource.create(attributes={
        ResourceAttributes.SERVICE_NAME: service_name
    })

    provider = TracerProvider(resource=resource)
    
    # Send traces over gRPC
    otlp_exporter = OTLPSpanExporter(endpoint=endpoint, insecure=True)
    processor = BatchSpanProcessor(otlp_exporter)
    provider.add_span_processor(processor)
    
    trace.set_tracer_provider(provider)
    
    # Auto-instrument FastAPI routes
    FastAPIInstrumentor.instrument_app(app, tracer_provider=provider)
    
    logger.info(f"OpenTelemetry configured for {service_name} exporting to {endpoint}")
    return provider
