from .sku_manager import SKUManager, SKU
import logging

logger = logging.getLogger(__name__)

class QuotaEnforcer:
    """
    Enforces commercial quotas based on the organization's active SKU.
    """
    
    def __init__(self, sku_manager: SKUManager):
        self.sku_manager = sku_manager
        
    async def check_quota(self, org_id: str, current_sku: SKU, current_month_usage: int) -> bool:
        """
        Returns True if the request is allowed, False if quota exceeded.
        """
        features = self.sku_manager.get_features(current_sku)
        max_req = features.get("max_requests_per_month")
        
        if current_month_usage >= max_req:
            logger.warning(f"Org {org_id} (SKU: {current_sku.value}) exceeded monthly quota of {max_req}.")
            return False
            
        return True
        
    async def check_feature_access(self, org_id: str, current_sku: SKU, feature: str) -> bool:
        """
        Returns True if the org's SKU allows access to the feature.
        """
        has_access = self.sku_manager.has_feature(current_sku, feature)
        if not has_access:
            logger.warning(f"Org {org_id} attempted to use {feature}, which is blocked on {current_sku.value} tier.")
        return has_access
