from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter
# In production, import OTLPSpanExporter
# from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.requests import RequestsInstrumentor
from opentelemetry.instrumentation.redis import RedisInstrumentor
import os
import logging

logger = logging.getLogger(__name__)

def setup_distributed_tracing(app):
    """
    Initialize OpenTelemetry distributed tracing across the platform.
    Instruments FastAPI, outbound HTTP requests, and Redis.
    """
    from config.settings import get_settings
    if get_settings().enable_tracing:
        provider = TracerProvider()
        
        # Replace ConsoleSpanExporter with OTLPSpanExporter to Jaeger/Tempo in production
        # otlp_exporter = OTLPSpanExporter(endpoint=os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://jaeger:4317"))
        # processor = BatchSpanProcessor(otlp_exporter)
        
        if os.getenv("TESTING") != "1":
            processor = BatchSpanProcessor(ConsoleSpanExporter())
            provider.add_span_processor(processor)
            trace.set_tracer_provider(provider)

        # Instrument core layers
        FastAPIInstrumentor.instrument_app(app)
        RequestsInstrumentor().instrument()
        RedisInstrumentor().instrument()
        
        logger.info("OpenTelemetry distributed tracing enabled.")
        return True
    return False
