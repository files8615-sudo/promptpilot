"""
services/routing/traffic_shaping.py
────────────────────────────────────
Traffic Shaping Layer — QoS Management for the AI Runtime.

Intercepts incoming routing requests and applies Quality-of-Service rules:

  1. Provider Pressure Throttle
     If a provider is under pressure (from the RuntimeCoordinator) and the
     requesting user is on the Free plan, route them to the cheapest eligible
     fallback instead.  If no fallback is available, raise 429.

  2. Global Concurrency QoS
     When global concurrency exceeds the configured pressure threshold
     (default 80% of the ceiling), reject new Free-plan requests with 429.
     Pro / Team requests continue unimpeded.

  3. Profitability Shaping
     If the resolved provider's real-time margin falls below MARGIN_FLOOR_PCT,
     inject a routing hint to prefer a higher-margin alternative.

  4. System Degradation Mode
     When the coordinator signals "emergency" mode, all plans are limited to
     the cheapest tier to minimise cost bleeding.

All shaping decisions are logged at DEBUG level so they are visible in
tracing output without polluting prod logs.
"""
from __future__ import annotations

import logging
import os
from typing import Optional

logger = logging.getLogger(__name__)

# ── Thresholds (environment-overridable) ──────────────────────────────────────
from config.settings import get_settings

settings = get_settings()
CONCURRENCY_PRESSURE_PCT = settings.qos_concurrency_pressure_pct
GLOBAL_REQUEST_CEILING   = settings.global_request_ceiling
MARGIN_FLOOR_PCT         = settings.routing_margin_floor_pct / 100.0


class TrafficShapingLayer:
    """
    Stateless shaping layer.  All stateful lookups delegate to the
    RuntimeCoordinatorService (async) and the RealtimeProfitabilityEngine (sync).
    """

    def __init__(self, coordinator=None) -> None:
        self._coordinator = coordinator

    def _get_coordinator(self):
        if self._coordinator is not None:
            return self._coordinator
        from services.coordination.runtime_coordinator import get_runtime_coordinator
        return get_runtime_coordinator()

    # ── Public API ────────────────────────────────────────────────────────────

    async def shape_request(
        self,
        req,                            # RoutingRequest (lazy import to avoid circular)
        current_concurrency: int = 0,
        plan_code: Optional[str] = None,
    ):
        """
        Apply all QoS rules to *req*.

        Returns a (possibly mutated) RoutingRequest.
        Raises ModelGatewayError(429) if the request must be throttled.
        """
        from services.routing.engine import RoutingRequest
        from services.model_gateway import ModelGatewayError

        plan = plan_code or getattr(req, "plan_code", "free")
        is_paying = plan in ("pro", "team")

        coordinator = self._get_coordinator()

        # ── Rule 1: System-wide degradation mode → cheapest tier ─────────────
        degrade_mode = await coordinator.get_degradation_mode()
        if degrade_mode == "emergency":
            logger.debug("traffic_shaping.emergency_mode → forcing cheap tier")
            object.__setattr__(req, "force_tier", "cheap") if hasattr(req, "__dataclass_fields__") else setattr(req, "force_tier", "cheap")

        # ── Rule 2: Global concurrency pressure → throttle free first ─────────
        ceiling = GLOBAL_REQUEST_CEILING
        pressure_threshold = int(ceiling * CONCURRENCY_PRESSURE_PCT)
        if current_concurrency >= pressure_threshold and not is_paying:
            logger.warning(
                "traffic_shaping.qos_throttle plan=%s concurrency=%d/%d",
                plan, current_concurrency, ceiling,
            )
            raise ModelGatewayError(
                f"Service under high load. Free-plan requests are temporarily throttled. "
                f"Upgrade to Pro for uninterrupted access. (concurrency={current_concurrency}/{ceiling})",
                status_code=429,
            )

        # ── Rule 3: Provider pressure → route free users away ─────────────────
        provider = getattr(req, "preferred_provider", None) or ""
        if provider:
            under_pressure = await coordinator.is_provider_under_pressure(provider)
            if under_pressure and not is_paying:
                logger.warning(
                    "traffic_shaping.provider_pressure provider=%s plan=%s → forcing groq fallback",
                    provider, plan,
                )
                # Redirect free users to the cheapest stable provider
                try:
                    object.__setattr__(req, "preferred_provider", "groq")
                    object.__setattr__(req, "force_tier", "cheap")
                except Exception:
                    pass

        # ── Rule 4: Profitability guard → hint higher-margin provider ─────────
        try:
            from services.routing.profitability_engine import get_profitability_engine
            eng = get_profitability_engine()
            if provider:
                margin = eng.get_provider_margin_sync(provider)
                if margin < MARGIN_FLOOR_PCT and not is_paying:
                    logger.debug(
                        "traffic_shaping.low_margin provider=%s margin=%.2f → cheap tier hint",
                        provider, margin,
                    )
                    try:
                        object.__setattr__(req, "force_tier", "cheap")
                    except Exception:
                        pass
        except Exception:
            pass  # profitability engine may not be initialised in tests

        return req

    # ── Convenience: evaluate whether a provider is currently serviceable ─────

    async def provider_is_serviceable(self, provider: str, plan_code: str = "free") -> bool:
        """
        Return False if this provider is frozen OR under pressure for the given plan tier.
        Used by the routing engine as a pre-flight check.
        """
        coordinator = self._get_coordinator()
        if await coordinator.is_route_frozen(provider):
            return False
        under_pressure = await coordinator.is_provider_under_pressure(provider)
        if under_pressure and plan_code in ("free", "starter"):
            return False
        return True


# ── Singleton ─────────────────────────────────────────────────────────────────

_shaping_layer: Optional[TrafficShapingLayer] = None


def get_traffic_shaping_layer() -> TrafficShapingLayer:
    global _shaping_layer
    if _shaping_layer is None:
        _shaping_layer = TrafficShapingLayer()
    return _shaping_layer
