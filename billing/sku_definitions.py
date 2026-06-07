from enum import Enum
from typing import Dict, Any, List

class SKU(Enum):
    DEVELOPER = "developer"
    PRO = "pro"
    ENTERPRISE = "enterprise"
    SOVEREIGN = "sovereign"
    AUTONOMOUS = "autonomous"

class SKUManager:
    """
    Commercial Productization.
    Simplifies sales and feature gating through defined enterprise tiers.
    """
    
    SKU_FEATURES: Dict[SKU, List[str]] = {
        SKU.DEVELOPER: [
            "single_region", 
            "basic_routing"
        ],
        SKU.PRO: [
            "single_region", 
            "basic_routing", 
            "multi_provider", 
            "incident_replay"
        ],
        SKU.ENTERPRISE: [
            "single_region", 
            "basic_routing", 
            "multi_provider", 
            "incident_replay",
            "multi_region_federation",
            "governance_policies",
            "spend_intelligence"
        ],
        SKU.SOVEREIGN: [
            "air_gapped_deployment",
            "byom_bring_your_own_model",
            "strict_residency",
            "trust_attestations"
        ],
        SKU.AUTONOMOUS: [
            "swarm_orchestration",
            "auto_remediation",
            "ai_safety_blast_radius"
        ]
    }
    
    def has_feature(self, sku: SKU, feature: str) -> bool:
        return feature in self.SKU_FEATURES.get(sku, [])
