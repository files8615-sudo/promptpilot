from enum import Enum
from typing import Dict, Any

class SKU(Enum):
    DEVELOPER = "developer"
    PRO = "pro"
    ENTERPRISE = "enterprise"

class SKUManager:
    """
    Commercial Packaging: Defines the core SKUs and Feature Flags.
    """
    
    # Feature flag definitions per SKU
    FEATURES = {
        SKU.DEVELOPER: {
            "max_requests_per_month": 100_000,
            "can_use_custom_models": False,
            "has_sla": False,
            "policy_engine_enabled": False,
            "data_retention_days": 7
        },
        SKU.PRO: {
            "max_requests_per_month": 5_000_000,
            "can_use_custom_models": True,
            "has_sla": True,
            "policy_engine_enabled": True,
            "data_retention_days": 30
        },
        SKU.ENTERPRISE: {
            "max_requests_per_month": float('inf'),
            "can_use_custom_models": True,
            "has_sla": True,
            "policy_engine_enabled": True,
            "data_retention_days": 365,
            "saml_sso_enabled": True,
            "vpc_peering_enabled": True
        }
    }

    def get_features(self, sku: SKU) -> Dict[str, Any]:
        return self.FEATURES.get(sku, self.FEATURES[SKU.DEVELOPER])
        
    def has_feature(self, sku: SKU, feature_name: str) -> bool:
        features = self.get_features(sku)
        return features.get(feature_name, False)
