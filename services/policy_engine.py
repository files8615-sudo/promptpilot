import logging
import time
import threading
from dataclasses import dataclass
from typing import Optional, Dict, Any, Tuple
from fastapi import Request, HTTPException, WebSocket

from services.auth_service import resolve_local_user_id_from_sub
from services.tenant_context import resolve_tenant_context, bind_db_tenant_context, TenantContext
from database.models import AsyncSessionLocal, Plan
from governance_service import GovernanceService
from sqlalchemy import select
from shared_state import enforce_rate_limit
from services.costing import compute_cost_usd

logger = logging.getLogger(__name__)

FAST_MODE_ALLOWED_MODELS = {
    "llama-3.1-8b-instant",
    "llama3.1",
    "gemini-1.5-flash",
}

class ExecutionPolicyEngine:
    """
    Centralized policy engine for all execution paths (Sync, Async, SSE, WebSocket).
    Enforces unified authentication, authorization, quota checks, cost accounting,
    and routing prioritization to eliminate drift.
    """

    @classmethod
    async def enforce_rate_limits(cls, request: Request, endpoint: str, limit: int, window_seconds: int) -> None:
        """Unified rate limiting."""
        await enforce_rate_limit(request, endpoint, limit, window_seconds)

    @classmethod
    async def resolve_and_bind_context(cls, subject: str, requested_org_id: Optional[int] = None) -> TenantContext:
        """Resolve and bind tenant context for the request, shared across all execution paths."""
        async with AsyncSessionLocal() as db:
            tenant = await resolve_tenant_context(db, subject=subject, requested_org_id=requested_org_id)
            await bind_db_tenant_context(db, tenant)
            return tenant

    @classmethod
    async def resolve_user_quota_and_priority(cls, subject: str, org_id: Optional[int] = None, payload: Optional[dict] = None) -> Tuple[Optional[int], str]:
        """
        Ensures identical quota checking and priority resolution across all execution modes.
        Checks prompt quota and returns (local_user_id, priority).
        """
        priority = "normal"
        local_user_id = None
        
        async with AsyncSessionLocal() as db:
            local_user_id = await resolve_local_user_id_from_sub(db, subject)
            if local_user_id is None:
                # P-15: Return 401, not 500. A provisioning failure is an
                # authentication-context failure, not an internal server error.
                # Returning 500 fires false-positive incident alerts and reveals
                # that a user-provisioning step exists in the system architecture.
                raise HTTPException(
                    status_code=401,
                    detail="Authentication context could not be established",
                )

            governance = GovernanceService(db)
            import uuid
            if payload is None:
                payload = {}
            request_id = payload.get("request_id") or str(uuid.uuid4())
            payload["request_id"] = request_id
            
            await governance.reserve_cost(
                request_id=request_id,
                user_id=local_user_id,
                organization_id=org_id,
                # Prevent LLM Resource Exhaustion by serializing the entire payload
                # This ensures malicious arrays or extra keys still consume quota.
                input_text=str(payload)
            )
            await db.commit()

            try:
                sub = await governance.get_or_create_subscription(local_user_id)
                result = await db.execute(select(Plan).filter(Plan.id == sub.plan_id))
                plan = result.scalars().first()
                if plan:
                    from services.plan_config import plan_from_db_code
                    if plan_from_db_code(plan.code) in {"pro", "team"}:
                        priority = "high"
            except Exception as exc:
                logger.warning("Priority lookup failed for %s: %s", subject, exc)

        return local_user_id, priority

    @classmethod
    def normalize_and_coerce_mode(cls, request_data: dict) -> None:
        """Normalizes target mode and coerces model for fast mode, identical for all paths."""
        candidate = (request_data.get("target_mode") or "auto").strip().lower()
        if candidate == "smart":
            candidate = "pro"
        elif candidate not in {"auto", "fast", "pro", "architect"}:
            candidate = "auto"
        request_data["target_mode"] = candidate

        if candidate == "fast":
            request_data["model_provider"] = "groq"
            if request_data.get("model_name") not in FAST_MODE_ALLOWED_MODELS:
                request_data["model_name"] = "llama-3.1-8b-instant"

    @classmethod
    def estimate_admission_cost(cls, payload: dict) -> float:
        """Unified cost estimation heuristic."""
        mode = payload.get("target_mode", "auto")
        # Prevent LLM Resource Exhaustion by serializing the entire payload for token estimation
        # This prevents attackers from submitting massive payloads with no "raw_prompt" to bypass quota limiters.
        in_tokens = max(1, len(str(payload)) // 4)
        out_tokens = {"fast": 300, "pro": 700, "architect": 1200}.get(mode, 700)
        model = (payload.get("model_name") or "llama-3.1-8b-instant").strip()
        return compute_cost_usd(model, in_tokens, out_tokens)

    @classmethod
    async def enforce_cost_admission(cls, subject: str, priority: str, payload: dict) -> None:
        """Cost admission is enforced by Postgres-backed reserve_cost()."""
        return

    @classmethod
    async def pre_execution_policy(cls, subject: str, payload: dict, requested_org_id: Optional[int] = None) -> Tuple[TenantContext, Optional[int], str]:
        """
        Executes the full pre-execution policy pipeline:
        1. Tenant binding
        2. Quota check & priority
        3. Normalization & Coercion
        4. Cost Admission Guardrail
        """
        tenant = await cls.resolve_and_bind_context(subject, requested_org_id)
        cls.normalize_and_coerce_mode(payload)
        local_user_id, priority = await cls.resolve_user_quota_and_priority(subject, tenant.org_id, payload)
        await cls.enforce_cost_admission(subject, priority, payload)
        return tenant, local_user_id, priority

@dataclass
class PolicyDecision:
    mode: str  # NORMAL, HIGH_LOAD, INCIDENT, COST_PRESSURE
    decision_reason: str
    intensity: str  # low, standard, high
    
class FleetPolicyEngine:
    """
    Coordinates fleet-wide behavior. Sits above Triage Router.
    Maps (provider health, drift, cost pressure, queue) -> PolicyDecision.

    P-13: Uses threading.Lock to protect shared mutable state (global_mode,
    last_mode_change) against torn reads/writes when evaluate_global_state is
    called from background threads (arq workers, BackgroundTasks) concurrently
    with asyncio request handlers in the same process. asyncio.Lock cannot be
    used here because evaluate_global_state is a synchronous method.
    """
    def __init__(self):
        self.global_mode = "NORMAL"
        self.last_mode_change = 0.0
        self._state_lock = threading.Lock()  # P-13: guards global_mode + last_mode_change

    def evaluate_global_state(self, provider_router, queue_manager, budget_pressure: float) -> PolicyDecision:
        """Evaluate signals and return the current execution policy."""
        now = time.time()

        healthy = provider_router.get_healthy_providers()
        queue_size = getattr(queue_manager, "get_queue_depth", lambda: 0)()

        new_mode = "NORMAL"
        reason = "All systems healthy"
        intensity = "standard"

        if not healthy:
            new_mode = "INCIDENT"
            reason = "No healthy providers available"
            intensity = "low"
        elif queue_size > 100:
            new_mode = "HIGH_LOAD"
            reason = f"Queue load elevated ({queue_size} items)"
            intensity = "low"
        elif budget_pressure > 0.8:
            new_mode = "COST_PRESSURE"
            reason = f"Budget pressure at {budget_pressure:.1%}"
            intensity = "low"

        # P-13: Hold lock while reading AND writing global_mode / last_mode_change
        # to guarantee atomicity across threads. The lock is released before
        # returning so it is never held across I/O or long computations.
        with self._state_lock:
            current_mode = self.global_mode
            if new_mode != current_mode:
                if now - self.last_mode_change > 300:  # 5-min cooldown
                    logger.warning(
                        "[FleetPolicyEngine] Global Mode: %s -> %s. Reason: %s",
                        current_mode, new_mode, reason,
                    )
                    self.global_mode = new_mode
                    self.last_mode_change = now
                else:
                    new_mode = current_mode
                    reason = f"Maintained {current_mode} due to stability budget"

        return PolicyDecision(mode=new_mode, decision_reason=reason, intensity=intensity)

fleet_policy_engine = FleetPolicyEngine()
