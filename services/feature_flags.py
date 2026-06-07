"""Feature Flags Service for Gradual Billing Rollout

Enables canary deployment and A/B testing of:
- GST/Tax calculation
- Enterprise overage billing
- Auto-account-disable on abuse
- New pricing tiers
- Semantic cache layers

Flags are persisted in DB (easy to toggle live without redeployment).
"""
import logging
from typing import Dict, Optional
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import AsyncSessionLocal

logger = logging.getLogger(__name__)


# Default feature flag values (overridden by DB)
DEFAULT_FLAGS = {
    "gst_calculation_enabled": False,  # Tax rules need legal review before enabling
    "enterprise_overage_enabled": True,
    "auto_disable_on_abuse_enabled": False,  # Requires manual review before auto-disabling
    "semantic_cache_l2_enabled": True,
    "semantic_cache_l3_org_cache_enabled": True,
    "semantic_cache_l4_context_fragment_enabled": True,
    "multi_layer_cache_enabled": True,
    "risk_engine_enabled": True,
    "reconciliation_audit_enabled": True,
    "webhook_signature_verification_enabled": True,  # Critical: always on
    "payment_provider_razorpay_enabled": True,
    "payment_provider_stripe_enabled": True,
}


class FeatureFlag:
    """Feature flag with metadata."""
    
    def __init__(
        self,
        name: str,
        enabled: bool,
        rollout_percentage: int = 100,  # Percentage of users/orgs to enable for
        description: str = "",
        created_at: Optional[datetime] = None,
    ):
        self.name = name
        self.enabled = enabled
        self.rollout_percentage = rollout_percentage
        self.description = description
        self.created_at = created_at or datetime.now(timezone.utc)
    
    def to_dict(self) -> dict:
        return {
            'name': self.name,
            'enabled': self.enabled,
            'rollout_percentage': self.rollout_percentage,
            'description': self.description,
            'created_at': self.created_at.isoformat(),
        }


class FeatureFlagManager:
    """Manager for feature flag evaluation and rollout."""
    
    def __init__(self):
        self._flags_cache: Dict[str, FeatureFlag] = {}
        self._cache_ttl = 60  # seconds
        self._last_refresh = 0
    
    async def is_enabled(
        self,
        flag_name: str,
        org_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> bool:
        """Check if a feature flag is enabled for an org/user.
        
        Respects rollout_percentage for gradual rollout.
        """
        await self._refresh_flags_if_stale()
        
        flag = self._flags_cache.get(flag_name)
        if not flag:
            logger.warning("Unknown feature flag: %s", flag_name)
            return DEFAULT_FLAGS.get(flag_name, False)
        
        if not flag.enabled:
            return False
        
        # If rollout_percentage < 100, check hash of org/user
        if flag.rollout_percentage < 100:
            context = org_id or user_id or "unknown"
            hash_val = hash(context) % 100
            if hash_val >= flag.rollout_percentage:
                return False
        
        return True
    
    async def set_flag(
        self,
        db: AsyncSession,
        flag_name: str,
        enabled: bool,
        rollout_percentage: int = 100,
        description: str = "",
    ) -> None:
        """Update a feature flag (admin operation)."""
        sql = text(
            """
            INSERT INTO feature_flags (name, enabled, rollout_percentage, description, updated_at)
            VALUES (:name, :enabled, :rollout_percentage, :description, now())
            ON CONFLICT (name) DO UPDATE SET
                enabled = :enabled,
                rollout_percentage = :rollout_percentage,
                description = :description,
                updated_at = now()
            """
        )
        await db.execute(sql, {
            'name': flag_name,
            'enabled': enabled,
            'rollout_percentage': rollout_percentage,
            'description': description,
        })
        await db.commit()
        
        # Invalidate cache
        self._last_refresh = 0
        logger.info("Feature flag updated: %s enabled=%s rollout=%d%%", flag_name, enabled, rollout_percentage)
    
    async def _refresh_flags_if_stale(self) -> None:
        """Load flags from DB if cache expired."""
        import time
        now = time.time()
        
        if now - self._last_refresh < self._cache_ttl:
            return  # Cache still fresh
        
        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(text(
                    "SELECT name, enabled, rollout_percentage, description FROM feature_flags"
                ))
                
                self._flags_cache = {}
                for row in result.fetchall():
                    flag = FeatureFlag(
                        name=row[0],
                        enabled=row[1],
                        rollout_percentage=row[2],
                        description=row[3],
                    )
                    self._flags_cache[flag.name] = flag
                
                self._last_refresh = now
                logger.debug("Feature flags refreshed: %d flags", len(self._flags_cache))
        
        except Exception as exc:
            logger.warning("Failed to refresh feature flags: %s, using defaults", exc)
            self._flags_cache = {
                name: FeatureFlag(name, enabled, description="default")
                for name, enabled in DEFAULT_FLAGS.items()
            }


# Global singleton
_feature_flag_manager = FeatureFlagManager()


def get_feature_flag_manager() -> FeatureFlagManager:
    """Get the global feature flag manager."""
    return _feature_flag_manager


async def is_feature_enabled(
    flag_name: str,
    org_id: Optional[str] = None,
    user_id: Optional[str] = None,
) -> bool:
    """Convenience function to check if a feature is enabled."""
    return await _feature_flag_manager.is_enabled(flag_name, org_id, user_id)


# Example usage in billing code:
# if await is_feature_enabled("gst_calculation_enabled", org_id=org_id):
#     tax_amount = calculate_gst(gross_amount, customer_state)
# else:
#     tax_amount = 0
