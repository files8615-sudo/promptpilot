import logging
import random
from enum import Enum
from typing import Dict, Any, List

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

class TrustTier(str, Enum):
    TRUSTED = "trusted"
    STANDARD = "standard"
    SUSPICIOUS = "suspicious"
    RESTRICTED = "restricted"
    BANNED = "banned"

class ProviderReliability(BaseModel):
    provider_id: str
    reliability_score: float = Field(..., ge=0.0, le=1.0, description="0.0 to 1.0 score")
    error_rate: float
    latency_drift_ms: float
    status: str

class TenantAbuseScore(BaseModel):
    tenant_id: str
    abuse_score: float = Field(..., ge=0.0, le=100.0, description="0 to 100 score, higher is worse")
    trust_tier: TrustTier
    flagged_anomalies: List[str]

class ReputationSystem:
    """
    Runtime Reputation System for assessing provider reliability and tenant trustworthiness.
    """
    def __init__(self) -> None:
        # In a real scenario, this would use aioredis for fetching real-time sliding window metrics
        # and Async SQLAlchemy for fetching historical configurations and events.
        pass

    async def _get_recent_provider_metrics(self, provider_id: str) -> Dict[str, Any]:
        """
        Mocks fetching recent telemetry for a provider to calculate reliability.
        """
        # Mock recent error rate and latency drift
        return {
            "total_requests": random.randint(1000, 10000),
            "failed_requests": random.randint(0, 50),
            "baseline_latency_ms": 400.0,
            "recent_latency_ms": 400.0 + random.uniform(-50.0, 150.0)
        }

    async def calculate_provider_reliability(self, provider_id: str) -> dict:
        """
        Calculates a dynamic reliability score for a provider based on recent errors and latency drift.
        
        Args:
            provider_id: The identifier of the AI provider.
            
        Returns:
            A dictionary containing the reliability score and associated metrics.
        """
        logger.info(f"Calculating reliability score for provider '{provider_id}'.")
        
        try:
            metrics = await self._get_recent_provider_metrics(provider_id)
            total = metrics["total_requests"]
            failed = metrics["failed_requests"]
            
            error_rate = failed / total if total > 0 else 0.0
            latency_drift = metrics["recent_latency_ms"] - metrics["baseline_latency_ms"]
            
            # Base score is 1.0, deduct based on error rate and severe latency drift
            error_penalty = min(error_rate * 10, 0.5)  # up to 0.5 penalty for 5% error rate
            latency_penalty = 0.0
            if latency_drift > 50.0:
                latency_penalty = min((latency_drift - 50.0) / 500.0, 0.3)
                
            reliability_score = max(0.0, 1.0 - error_penalty - latency_penalty)
            
            status = "healthy"
            if reliability_score < 0.5:
                status = "critical"
            elif reliability_score < 0.8:
                status = "degraded"
                
            reliability = ProviderReliability(
                provider_id=provider_id,
                reliability_score=round(reliability_score, 4),
                error_rate=round(error_rate, 4),
                latency_drift_ms=round(latency_drift, 2),
                status=status
            )
            
            logger.info(f"Provider '{provider_id}' reliability score: {reliability_score:.2f} ({status})")
            return reliability.model_dump(mode="json")
            
        except Exception as e:
            logger.exception(f"Error calculating reliability for provider '{provider_id}': {e}")
            raise

    async def _get_tenant_security_events(self, tenant_id: str) -> Dict[str, Any]:
        """
        Mocks fetching security events and rate limit counters for a tenant.
        """
        return {
            "jailbreak_attempts": random.randint(0, 5),
            "rate_limit_breaches": random.randint(0, 20),
            "suspicious_ips": random.randint(0, 2)
        }

    async def calculate_tenant_abuse_score(self, tenant_id: str) -> dict:
        """
        Calculates an abuse score for a tenant based on mock security anomalies, 
        jailbreak attempts, and rate limit breaches. Returns a trust tier.
        
        Args:
            tenant_id: The identifier of the tenant.
            
        Returns:
            A dictionary containing the abuse score, trust tier, and flagged anomalies.
        """
        logger.info(f"Calculating abuse score for tenant '{tenant_id}'.")
        
        try:
            events = await self._get_tenant_security_events(tenant_id)
            
            jailbreaks = events["jailbreak_attempts"]
            rate_limits = events["rate_limit_breaches"]
            suspicious_ips = events["suspicious_ips"]
            
            score = 0.0
            anomalies = []
            
            # Jailbreak attempts are highly penalized
            if jailbreaks > 0:
                score += jailbreaks * 15.0
                anomalies.append(f"{jailbreaks} jailbreak attempt(s) detected")
                
            # Rate limit breaches indicate potential scraping/abuse
            if rate_limits > 5:
                score += (rate_limits - 5) * 2.0
                anomalies.append(f"High volume of rate limit breaches ({rate_limits})")
                
            # Suspicious IPs
            if suspicious_ips > 0:
                score += suspicious_ips * 10.0
                anomalies.append(f"Traffic from {suspicious_ips} suspicious IP(s)")
                
            score = min(score, 100.0)
            
            if score >= 80.0:
                tier = TrustTier.BANNED
            elif score >= 50.0:
                tier = TrustTier.RESTRICTED
            elif score >= 20.0:
                tier = TrustTier.SUSPICIOUS
            elif score == 0.0:
                tier = TrustTier.TRUSTED
            else:
                tier = TrustTier.STANDARD
                
            tenant_score = TenantAbuseScore(
                tenant_id=tenant_id,
                abuse_score=round(score, 2),
                trust_tier=tier,
                flagged_anomalies=anomalies
            )
            
            logger.info(f"Tenant '{tenant_id}' abuse score: {score:.2f} (Tier: {tier.value})")
            return tenant_score.model_dump(mode="json")
            
        except Exception as e:
            logger.exception(f"Error calculating abuse score for tenant '{tenant_id}': {e}")
            raise
