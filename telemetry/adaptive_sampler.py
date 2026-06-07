"""
telemetry/adaptive_sampler.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Adaptive tail-based sampler for OpenTelemetry.

Decision logic (in priority order):
  1. ALWAYS sample if span has error status
  2. ALWAYS sample if stage.latency_ms exceeds the SLO threshold
  3. ALWAYS sample if tenant is marked as high-priority in Redis
  4. ALWAYS sample for internal/governance/escalation spans
  5. Apply per-tenant rate (from TenantSampler cache)
  6. Fall back to global TraceIdRatioBased rate

The sampler is registered as a custom OTel Sampler and integrates
with the existing services/opentelemetry_setup.py.
"""
from __future__ import annotations

import logging
import os
import random
from typing import Optional, Sequence

logger = logging.getLogger(__name__)

# SLO ceiling: any span slower than this is force-sampled
_SLO_LATENCY_MS = float(os.getenv("OTEL_SLO_LATENCY_MS", "2000"))
_GLOBAL_SAMPLE_RATE = float(os.getenv("OTEL_TRACES_SAMPLE_RATE", "0.1"))

# Spans matching these operation prefixes are always sampled
_ALWAYS_SAMPLE_PREFIXES = frozenset({
    "governance.",
    "policy.",
    "escalation.",
    "dag.execute",
    "dag.node",
    "replay.",
})

# High-priority tenants cache (populated by TenantSampler)
_HIGH_PRIORITY_TENANTS: set[str] = set()


def register_high_priority_tenant(tenant_id: str) -> None:
    """Mark a tenant for 100% trace sampling. Called by TenantSampler on load."""
    _HIGH_PRIORITY_TENANTS.add(tenant_id)


def deregister_high_priority_tenant(tenant_id: str) -> None:
    """Remove a tenant from 100% sampling."""
    _HIGH_PRIORITY_TENANTS.discard(tenant_id)


try:
    from opentelemetry.sdk.trace.sampling import (
        Decision,
        ParentBased,
        Sampler,
        SamplingResult,
        TraceIdRatioBased,
    )
    from opentelemetry.trace import Link, SpanContext, SpanKind
    from opentelemetry.util.types import Attributes

    _base_ratio_sampler = TraceIdRatioBased(_GLOBAL_SAMPLE_RATE)

    class AdaptiveTailSampler(Sampler):
        """
        Production adaptive tail sampler.

        Integrates with OTel SDK as a custom Sampler.
        Use via: TracerProvider(sampler=AdaptiveTailSampler())
        """

        def should_sample(
            self,
            parent_context: Optional[object],
            trace_id: int,
            name: str,
            kind: Optional[SpanKind] = None,
            attributes: Optional[Attributes] = None,
            links: Optional[Sequence[Link]] = None,
            trace_state: Optional[object] = None,
        ) -> SamplingResult:
            attrs = dict(attributes) if attributes else {}

            # Rule 1: Always sample errors
            if attrs.get("error", False) or attrs.get("exception.type"):
                return SamplingResult(Decision.RECORD_AND_SAMPLE, attrs)

            # Rule 2: Always sample slow spans (latency already set via attributes)
            latency = attrs.get("stage.latency_ms", 0)
            if latency and float(latency) > _SLO_LATENCY_MS:
                attrs["adaptive_sampler.reason"] = "slo_breach"
                return SamplingResult(Decision.RECORD_AND_SAMPLE, attrs)

            # Rule 3: Always sample high-priority tenants
            tenant_id = str(attrs.get("tenant.id", ""))
            if tenant_id in _HIGH_PRIORITY_TENANTS:
                attrs["adaptive_sampler.reason"] = "high_priority_tenant"
                return SamplingResult(Decision.RECORD_AND_SAMPLE, attrs)

            # Rule 4: Always sample critical platform spans
            for prefix in _ALWAYS_SAMPLE_PREFIXES:
                if name.startswith(prefix):
                    attrs["adaptive_sampler.reason"] = "critical_operation"
                    return SamplingResult(Decision.RECORD_AND_SAMPLE, attrs)

            # Rule 5/6: Use per-tenant or global rate
            sample_rate = _get_tenant_sample_rate(tenant_id) or _GLOBAL_SAMPLE_RATE
            if random.random() < sample_rate:
                attrs["adaptive_sampler.reason"] = f"rate:{sample_rate:.3f}"
                return SamplingResult(Decision.RECORD_AND_SAMPLE, attrs)

            return SamplingResult(Decision.DROP, attrs)

        def get_description(self) -> str:
            return (
                f"AdaptiveTailSampler("
                f"global_rate={_GLOBAL_SAMPLE_RATE}, "
                f"slo_ms={_SLO_LATENCY_MS}, "
                f"high_priority_tenants={len(_HIGH_PRIORITY_TENANTS)})"
            )

    # Per-tenant rate cache (populated by TenantSampler)
    _TENANT_RATES: dict[str, float] = {}

    def _get_tenant_sample_rate(tenant_id: str) -> Optional[float]:
        return _TENANT_RATES.get(tenant_id)

    def set_tenant_sample_rate(tenant_id: str, rate: float) -> None:
        """Called by TenantSampler when Redis config is loaded."""
        _TENANT_RATES[tenant_id] = max(0.0, min(1.0, rate))
        if rate >= 1.0:
            register_high_priority_tenant(tenant_id)
        else:
            deregister_high_priority_tenant(tenant_id)

    def build_sampler() -> Sampler:
        """
        Build the production sampler: AdaptiveTailSampler wrapped in ParentBased.
        ParentBased ensures that remote parents' sampling decisions are respected.
        """
        return ParentBased(AdaptiveTailSampler())

except ImportError:
    logger.warning("opentelemetry-sdk not installed; AdaptiveTailSampler is a no-op")

    def build_sampler():  # type: ignore[misc]
        return None

    def set_tenant_sample_rate(tenant_id: str, rate: float) -> None:  # type: ignore[misc]
        pass
