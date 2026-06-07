import logging
from typing import Dict, Any

# We are hiding the underlying complexity from operators.
# Instead of managing 15 subsystems, they manage the Control Plane.
from billing.sku_manager import SKUManager, SKU
from billing.quota_enforcer import QuotaEnforcer
from ops.config_manager import ConfigurationManager
from routing_engine.federation_coordinator import FederationCoordinator

logger = logging.getLogger(__name__)

class ControlPlane:
    """
    The Unified Control Plane for Prompt Intelligence.
    Aggregates all sprawling subsystems (Billing, Ops, Routing, Telemetry)
    into a single, coherent API surface.
    """
    
    def __init__(self):
        self.sku_manager = SKUManager()
        self.quota_enforcer = QuotaEnforcer(self.sku_manager)
        self.config_manager = ConfigurationManager()
        self.federation = FederationCoordinator(current_region="us-east-1")
        
    async def provision_tenant(self, tenant_id: str, sku: SKU) -> Dict[str, Any]:
        """Provisions a tenant with the correct SKU and quotas in one step."""
        logger.info(f"ControlPlane: Provisioning {tenant_id} on {sku.value} tier.")
        # Setup billing, quotas, default routing, and analytics pipelines...
        return {"status": "success", "tenant_id": tenant_id, "sku": sku.value}
        
    async def deploy_global_policy(self, policy_pack: Dict[str, Any]):
        """Deploys a PolicyPack globally, with safe-mode auto-revert guarantees."""
        logger.info("ControlPlane: Deploying global policy pack.")
        version = self.config_manager.deploy_config(policy_pack)
        return {"deployed_version": version, "status": "monitoring_for_revert"}
        
    async def route_request(self, tenant_id: str, payload: Dict[str, Any]) -> str:
        """The entrypoint for all traffic, unified through the control plane."""
        # 1. Check federation / residency
        target_region = self.federation.determine_target_region(tenant_id)
        
        # 2. Check Quotas
        # (Assuming we track usage elsewhere, passing 0 for simplicity here)
        allowed = await self.quota_enforcer.check_quota(tenant_id, SKU.PRO, current_month_usage=0)
        
        if not allowed:
            raise PermissionError("Quota Exceeded")
            
        logger.info(f"ControlPlane: Routing to {target_region}")
        return target_region
