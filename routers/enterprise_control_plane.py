import logging
import hmac
from typing import Optional, Dict, Any, List
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
import os

# Ensure logging is setup
logger = logging.getLogger(__name__)

# Setup governance audit logger
governance_logger = logging.getLogger("governance_audit")
governance_logger.setLevel(logging.INFO)
audit_handler = logging.FileHandler("noc_audit.log")
audit_handler.setFormatter(logging.Formatter('%(asctime)s - %(levelname)s - %(message)s'))
governance_logger.addHandler(audit_handler)

try:
    from services.control_plane.break_glass import check_break_glass
except ImportError:
    def check_break_glass() -> bool:
        return False


# --- Service & Dependency Imports ---
# Fallbacks are provided to ensure the router module loads even if the full 
# application structure isn't entirely initialized yet.
try:
    from services.auth_service import get_current_admin
except ImportError:
    # Fallback stub if auth_service is not yet implemented
    async def get_current_admin():
        pass

try:
    from services.control_plane.noc_service import NOCService
except ImportError:
    NOCService = Any  # type: ignore

try:
    from dependencies import get_noc_service, get_policy_engine_v2, get_timeline_reconstructor
except ImportError:
    # Dummy dependency injection functions to make the router completely standalone
    async def get_noc_service():
        raise NotImplementedError("NOC Service dependency not wired.")
        
    async def get_policy_engine_v2():
        class PolicyEngineStub:
            async def evaluate(self, tenant_id: str, context: Dict[str, Any]) -> Dict[str, Any]:
                return {"status": "allowed", "reason": "stubbed"}
        return PolicyEngineStub()
        
    async def get_timeline_reconstructor():
        class TimelineStub:
            async def reconstruct(self, request_id: str) -> List[Dict[str, Any]]:
                return [{"event": "stubbed_event", "timestamp": "now"}]
        return TimelineStub()

# --- Pydantic Models ---

class FreezeRequest(BaseModel):
    tenant_id: Optional[str] = Field(None, description="Optional tenant ID to freeze the provider for")
    secondary_approver_token: str = Field(..., description="Token required for secondary approval")
    override_blast_radius: bool = Field(False, description="Must be true if freezing globally (tenant_id is None)")

class DrainQueuesRequest(BaseModel):
    tenant_id: Optional[str] = Field(None, description="Optional tenant ID. If null, drains all queues.")

class ChaosTestRequest(BaseModel):
    scenario: str = Field(..., description="The chaos scenario to trigger, e.g., 'latency_injection'")
    target: str = Field(..., description="The target component, e.g., 'openai_client'")

class PolicyEvaluateRequest(BaseModel):
    tenant_id: str = Field(..., description="The tenant ID for policy evaluation")
    request_context: Dict[str, Any] = Field(..., description="The context of the request to evaluate")

class TimelineResponse(BaseModel):
    request_id: str
    events: List[Dict[str, Any]]

# --- Router Definition ---

router = APIRouter(
    prefix="/api/v1/admin/control-plane",
    tags=["Enterprise Control Plane", "NOC"],
    dependencies=[Depends(get_current_admin)]
)

@router.post("/providers/{provider_id}/freeze", status_code=status.HTTP_200_OK)
async def freeze_provider(
    provider_id: str,
    payload: FreezeRequest,
    noc_service: NOCService = Depends(get_noc_service)
):
    """
    Freeze a specific provider, optionally scoped to a particular tenant.
    """
    # SECURITY (CRIT-4): Compare against env var using constant-time HMAC to prevent
    # timing attacks and hardcoded-secret exploits.
    _approver_secret = os.environ.get("SECONDARY_APPROVER_TOKEN", "")
    if not _approver_secret:
        governance_logger.critical(
            "SECONDARY_APPROVER_TOKEN env var not configured — all freeze operations blocked"
        )
        raise HTTPException(
            status_code=503,
            detail="Secondary approver system not configured. Contact your administrator."
        )
    if not hmac.compare_digest(
        payload.secondary_approver_token.encode(),
        _approver_secret.encode()
    ):
        governance_logger.warning(f"Failed freeze attempt for {provider_id} due to invalid token")
        raise HTTPException(status_code=403, detail="Invalid secondary_approver_token")

    if payload.tenant_id is None and not payload.override_blast_radius:
        if not check_break_glass():
            governance_logger.warning(f"Failed global freeze attempt for {provider_id} due to missing override_blast_radius")
            raise HTTPException(status_code=400, detail="Global freeze requires override_blast_radius=True")
        else:
            governance_logger.warning(f"Global freeze for {provider_id} bypassing blast radius check due to break_glass")

    try:
        success = await noc_service.freeze_provider(provider_id=provider_id, tenant_id=payload.tenant_id)
        governance_logger.info(f"Provider {provider_id} frozen. tenant_id={payload.tenant_id}")
        return {
            "status": "success",
            "provider_id": provider_id,
            "frozen": success
        }
    except Exception as e:
        logger.error(f"Error freezing provider {provider_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An internal error occurred"
        )

@router.post("/providers/{provider_id}/unfreeze", status_code=status.HTTP_200_OK)
async def unfreeze_provider(
    provider_id: str,
    payload: FreezeRequest,
    noc_service: NOCService = Depends(get_noc_service)
):
    """
    Unfreeze a specific provider. Requires secondary approval token to prevent
    unauthorized re-enabling of a provider during an active incident.
    """
    # SECURITY (HIGH-3): Require secondary approval for unfreeze as well,
    # to prevent unauthorized re-enabling of a provider during an active incident response.
    _approver_secret = os.environ.get("SECONDARY_APPROVER_TOKEN", "")
    if not _approver_secret:
        governance_logger.critical("SECONDARY_APPROVER_TOKEN env var not set — unfreeze blocked")
        raise HTTPException(status_code=503, detail="Secondary approver system not configured")
    if not hmac.compare_digest(
        payload.secondary_approver_token.encode(),
        _approver_secret.encode()
    ):
        governance_logger.warning(
            f"Failed unfreeze attempt for {provider_id} due to invalid secondary approver token"
        )
        raise HTTPException(status_code=403, detail="Invalid secondary_approver_token")
    governance_logger.info(
        f"Unfreeze of provider {provider_id} approved by secondary token. tenant_id={payload.tenant_id}"
    )
    try:
        success = await noc_service.unfreeze_provider(provider_id=provider_id, tenant_id=payload.tenant_id)
        return {
            "status": "success",
            "provider_id": provider_id,
            "unfrozen": success
        }
    except Exception as e:
        logger.error(f"Error unfreezing provider {provider_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An internal error occurred"
        )

@router.post("/queues/drain", status_code=status.HTTP_200_OK)
async def drain_queues(
    payload: DrainQueuesRequest,
    noc_service: NOCService = Depends(get_noc_service)
):
    """
    Drain the processing queues gracefully. Can be scoped to a specific tenant.
    """
    try:
        success = await noc_service.drain_queues(tenant_id=payload.tenant_id)
        return {
            "status": "success",
            "drained": success
        }
    except Exception as e:
        logger.error(f"Internal error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An internal error occurred"
        )

@router.post("/chaos/trigger", status_code=status.HTTP_200_OK)
async def trigger_chaos_test(
    payload: ChaosTestRequest,
    noc_service: NOCService = Depends(get_noc_service)
):
    """
    Trigger a specific chaos engineering scenario against a given target.
    """
    try:
        success = await noc_service.trigger_chaos_test(scenario=payload.scenario, target=payload.target)
        return {
            "status": "success",
            "chaos_triggered": success,
            "scenario": payload.scenario,
            "target": payload.target
        }
    except Exception as e:
        logger.error(f"Error triggering chaos scenario '{payload.scenario}' on '{payload.target}': {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="An internal error occurred")

@router.post("/policy/evaluate", status_code=status.HTTP_200_OK)
async def evaluate_policy(
    payload: PolicyEvaluateRequest,
    policy_engine: Any = Depends(get_policy_engine_v2)
):
    """
    Evaluate an action against the policy engine v2 for a given tenant.
    """
    try:
        result = await policy_engine.evaluate(tenant_id=payload.tenant_id, context=payload.request_context)
        return {
            "status": "success",
            "evaluation_result": result
        }
    except Exception as e:
        logger.error(f"Error evaluating policy for tenant {payload.tenant_id}: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="An internal error occurred")

@router.get("/timeline/{request_id}", response_model=TimelineResponse, status_code=status.HTTP_200_OK)
async def get_timeline(
    request_id: str,
    timeline_reconstructor: Any = Depends(get_timeline_reconstructor)
):
    """
    Retrieve the reconstructed timeline of events for a given request ID.
    """
    try:
        events = await timeline_reconstructor.reconstruct(request_id=request_id)
        if not events:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, 
                detail="Timeline not found for the given request ID"
            )
        return TimelineResponse(request_id=request_id, events=events)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving timeline for request {request_id}: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="An internal error occurred")
