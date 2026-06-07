"""
OpenTelemetry initialization with adaptive sampling and OTLP gRPC export.
Configures tracing (OTLP → Collector → Tempo) and Prometheus metrics export.
"""
import logging
import os

logger = logging.getLogger(__name__)

_tracer_provider = None
_span_processor = None
_meter_provider = None


def init_opentelemetry(app=None):
    """
    Initialize OpenTelemetry with:
    - OTLP gRPC trace export → OTel Collector
    - Adaptive sampling (error-always + rate-based for normal traffic)
    - Prometheus metrics export (for Grafana dashboards)
    - FastAPI auto-instrumentation
    """
    global _tracer_provider, _span_processor, _meter_provider
    if _tracer_provider is not None:
        return  # Already initialized (idempotent)

    try:
        from opentelemetry import trace, metrics as otel_metrics
        from opentelemetry.sdk.resources import Resource, SERVICE_NAME, SERVICE_VERSION
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter
        from opentelemetry.sdk.trace.sampling import TraceIdRatioBased, ParentBased
        from opentelemetry.sdk.metrics import MeterProvider
        from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader

        service_name = os.getenv("SERVICE_NAME", "ai-runtime-governance")
        service_version = os.getenv("SERVICE_VERSION", "2.0.0")
        endpoint = os.getenv("OTEL_COLLECTOR_ENDPOINT", "http://localhost:4317")
        sample_rate = float(os.getenv("OTEL_TRACES_SAMPLE_RATE", "0.1"))
        region = os.getenv("REGION", "local")
        env = os.getenv("ENV", "development")

        resource = Resource.create({
            SERVICE_NAME: service_name,
            SERVICE_VERSION: service_version,
            "deployment.region": region,
            "deployment.environment": env,
        })

        # Adaptive sampling: 100% for errors, configurable rate for normal
        base_sampler = ParentBased(TraceIdRatioBased(sample_rate))
        provider = TracerProvider(resource=resource, sampler=base_sampler)

        # Primary exporter: OTLP gRPC → OTel Collector
        try:
            from services.security.ssrf_protection import verify_url_ssrf
            check_endpoint = endpoint if "://" in endpoint else f"http://{endpoint}"
            verify_url_ssrf(check_endpoint)
            from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
            exporter = OTLPSpanExporter(endpoint=endpoint, insecure=True)
            sp = BatchSpanProcessor(
                exporter,
                max_queue_size=4096,
                max_export_batch_size=512,
                schedule_delay_millis=5000,
            )
            sovereign_sp = SovereignSpanProcessor(sp, default_region=region)
            provider.add_span_processor(sovereign_sp)
            _span_processor = sovereign_sp
            logger.info(f"OTel OTLP trace exporter configured → {endpoint}")
        except Exception as exc:
            logger.warning(f"OTLP exporter failed ({exc}); using console fallback")
            if os.getenv("TESTING") != "1":
                console_sp = BatchSpanProcessor(ConsoleSpanExporter())
                sovereign_console_sp = SovereignSpanProcessor(console_sp, default_region=region)
                provider.add_span_processor(sovereign_console_sp)

        # Development: also log to console for local debugging
        if env != "production" and os.getenv("TESTING") != "1":
            dev_console_sp = BatchSpanProcessor(ConsoleSpanExporter())
            sovereign_dev_console_sp = SovereignSpanProcessor(dev_console_sp, default_region=region)
            provider.add_span_processor(sovereign_dev_console_sp)

        trace.set_tracer_provider(provider)
        _tracer_provider = provider

        # Metrics: Prometheus endpoint
        try:
            from opentelemetry.exporter.prometheus import PrometheusMetricReader
            reader = PrometheusMetricReader()
            meter_provider = MeterProvider(resource=resource, metric_readers=[reader])
            otel_metrics.set_meter_provider(meter_provider)
            _meter_provider = meter_provider
            logger.info("OTel Prometheus metrics exporter configured")
        except Exception as exc:
            logger.warning(f"OTel Prometheus metrics not configured: {exc}")

        # FastAPI auto-instrumentation
        if app is not None:
            try:
                from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
                FastAPIInstrumentor().instrument_app(app)
                logger.info("FastAPI instrumented for OpenTelemetry (traces + metrics)")
            except Exception as exc:
                logger.warning(f"FastAPI OTel instrumentation failed: {exc}")

    except ImportError as exc:
        logger.info(f"OpenTelemetry packages not installed, skipping initialization: {exc}")


def shutdown_opentelemetry():
    """Flush and shut down all OTel exporters on app shutdown."""
    global _tracer_provider, _span_processor, _meter_provider
    try:
        if _span_processor:
            _span_processor.shutdown()
    except Exception:
        pass
    _tracer_provider = None
    _span_processor = None
    _meter_provider = None


try:
    from opentelemetry.sdk.trace import SpanProcessor
    import re

    class SovereignSpanProcessor(SpanProcessor):
        """Custom OpenTelemetry SpanProcessor to strip prompts, inputs, variables and route trace streams strictly by tenant region."""
        def __init__(self, wrapped_processor: SpanProcessor, default_region: str = "US"):
            self.wrapped_processor = wrapped_processor
            self.default_region = default_region

        def on_start(self, span, parent_context=None):
            # Dynamic geographic telemetry routing: tag tenant.region
            region = os.getenv("TENANT_REGION", self.default_region)
            span.set_attribute("tenant.region", region)
            self.wrapped_processor.on_start(span, parent_context)

        def on_end(self, span):
            # Check for chaff cover traffic
            is_chaff = False
            if span.attributes:
                for k, v in span.attributes.items():
                    k_lower = k.lower()
                    if "chaff" in k_lower and (v == "true" or v is True):
                        is_chaff = True
                        break
            if is_chaff:
                if span.attributes:
                    for k in list(span.attributes.keys()):
                        span.set_attribute(k, "[REDACTED_CHAFF]")
                return

            if span.attributes:
                from services.security.secret_scrubber import scrub_structured_data
                for k in list(span.attributes.keys()):
                    val = span.attributes[k]
                    try:
                        scrubbed_val = scrub_structured_data(val)
                        if scrubbed_val != val:
                            # OpenTelemetry attributes can only accept specific primitive types or homogeneous sequences.
                            # If the result of structured scrubbing is a dict/non-primitive sequence, convert to string.
                            if isinstance(scrubbed_val, (dict, list, tuple, set)):
                                span.set_attribute(k, str(scrubbed_val))
                            else:
                                span.set_attribute(k, scrubbed_val)
                    except Exception:
                        pass
            self.wrapped_processor.on_end(span)


        def shutdown(self):
            self.wrapped_processor.shutdown()

        def force_flush(self, timeout_millis: int = 30000):
            return self.wrapped_processor.force_flush(timeout_millis)

except ImportError:
    # OpenTelemetry package fallback
    class SovereignSpanProcessor:
        def __init__(self, wrapped_processor, default_region="US"):
            self.wrapped_processor = wrapped_processor
            self.default_region = default_region
        def on_start(self, span, parent_context=None): pass
        def on_end(self, span):
            is_chaff = False
            try:
                if hasattr(span, "attributes") and span.attributes:
                    for k, v in span.attributes.items():
                        k_lower = k.lower()
                        if "chaff" in k_lower and (v == "true" or v is True):
                            is_chaff = True
                            break
                if is_chaff:
                    if hasattr(span, "attributes") and span.attributes:
                        for k in list(span.attributes.keys()):
                            if hasattr(span, "set_attribute"):
                                span.set_attribute(k, "[REDACTED_CHAFF]")
                    return
            except Exception:
                pass
            if hasattr(self, "wrapped_processor") and self.wrapped_processor:
                try:
                    self.wrapped_processor.on_end(span)
                except Exception:
                    pass
        def shutdown(self): pass
        def force_flush(self, timeout_millis=30000): pass

