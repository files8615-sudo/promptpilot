"""
Runtime Policy Engine — Centralized Routing Constraints

Defines runtime policies (e.g. enterprise_safe, cost_priority, performance_priority)
and resolves provider eligibility and fallback structures.
"""
from __future__ import annotations
import logging
from typing import Dict, List, Optional, Any
from services.routing.provider_registry import ProviderSpec, get_registry
from services.compliance_engine import SubprocessorWhitelist

logger = logging.getLogger(__name__)

class RuntimePolicy:
    def __init__(
        self,
        name: str,
        preferred_provider: Optional[str] = None,
        allowed_providers: Optional[List[str]] = None,
        blocked_providers: Optional[List[str]] = None,
        min_reliability: Optional[float] = None,
        max_latency_p95: Optional[float] = None,
        block_compliance: bool = False
    ):
        self.name = name
        self.preferred_provider = preferred_provider
        self.allowed_providers = allowed_providers
        self.blocked_providers = blocked_providers
        self.min_reliability = min_reliability
        self.max_latency_p95 = max_latency_p95
        self.block_compliance = block_compliance

    def is_provider_blocked(self, spec: ProviderSpec) -> bool:
        """Return True if the provider spec fails policy rules."""
        # 1. Check explicit allowed list
        if self.allowed_providers is not None and spec.provider_id not in self.allowed_providers:
            logger.debug("Policy %s blocked provider %s: not in allowed_providers", self.name, spec.provider_id)
            return True

        # 2. Check explicit blocked list
        if self.blocked_providers is not None and spec.provider_id in self.blocked_providers:
            logger.debug("Policy %s blocked provider %s: in blocked_providers", self.name, spec.provider_id)
            return True

        # 3. Check compliance whitelist
        if self.block_compliance:
            whitelist = SubprocessorWhitelist()
            if not whitelist.check_provider(spec.provider_id):
                logger.debug("Policy %s blocked provider %s: fails compliance whitelist", self.name, spec.provider_id)
                return True

        # 4. Check reliability threshold
        if self.min_reliability is not None:
            if spec.reliability.success_rate < self.min_reliability:
                logger.debug(
                    "Policy %s blocked provider %s: reliability %.3f < %.3f",
                    self.name, spec.provider_id, spec.reliability.success_rate, self.min_reliability
                )
                return True

        # 5. Check latency threshold
        if self.max_latency_p95 is not None:
            if spec.latency.p95_ms > self.max_latency_p95:
                logger.debug(
                    "Policy %s blocked provider %s: latency %.1fms > %.1fms",
                    self.name, spec.provider_id, spec.latency.p95_ms, self.max_latency_p95
                )
                return True

        return False


class RuntimePolicyEngine:
    def __init__(self) -> None:
        self.policies: Dict[str, RuntimePolicy] = {
            "enterprise_safe": RuntimePolicy(
                name="enterprise_safe",
                preferred_provider="anthropic",
                min_reliability=0.95,
                block_compliance=True
            ),
            "cost_priority": RuntimePolicy(
                name="cost_priority",
                preferred_provider="groq",
                min_reliability=0.85
            ),
            "performance_priority": RuntimePolicy(
                name="performance_priority",
                preferred_provider="openai",
                min_reliability=0.90,
                max_latency_p95=3000.0
            ),
            "default": RuntimePolicy(
                name="default"
            )
        }

    def get_policy(self, name: str) -> RuntimePolicy:
        return self.policies.get(name, self.policies["default"])

    def resolve_policy_name(self, plan_code: str) -> str:
        p = plan_code.lower()
        if p in ("enterprise", "team", "pro_plus"):
            return "enterprise_safe"
        if p in ("free", "cheap"):
            return "cost_priority"
        return "default"


_policy_engine: Optional[RuntimePolicyEngine] = None

def get_policy_engine() -> RuntimePolicyEngine:
    global _policy_engine
    if _policy_engine is None:
        _policy_engine = RuntimePolicyEngine()
    return _policy_engine
