"""
observability/
==============
Elite-tier observability stack for PromptPilot Enterprise.

Components:
  sdk          — core OTel SDK bootstrap (tracer, meter, logger)
  middleware    — FastAPI tracing + correlation middleware
  instruments  — domain-specific instrumentation (billing, WS, provider, Redis)
  exporters    — OTLP / Prometheus exporters
  metrics      — Prometheus metric definitions (counters, histograms, gauges)
"""
# Lazy imports — do NOT import at package init time to avoid bootstrap
# side-effects during test collection. Import from submodules directly.

