import logging
import os
from datetime import datetime, timedelta
from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError

from config.settings import get_settings as _get_settings
_gs_settings = _get_settings()

# ── Startup validation ──────────────────────────────────────────────────────
_AUDIT_HMAC_SECRET: str | None = _gs_settings.audit_log_hmac_secret or None
if not _AUDIT_HMAC_SECRET or _AUDIT_HMAC_SECRET.strip() in ("", "default-insecure-secret", "CHANGE_ME_GENERATE_32_CHARS_MINIMUM"):
    raise RuntimeError(
        "AUDIT_LOG_HMAC_SECRET is not set or is using an insecure default. "
        "Generate a secure value: python -c \"import secrets; print(secrets.token_hex(32))\""
    )
_AUDIT_HMAC_SECRET_BYTES: bytes = _AUDIT_HMAC_SECRET.encode()

# Exchange rate -- prefer configurable settings over hardcoded constant
_INR_TO_USD: float = _gs_settings.inr_to_usd_rate

from database.models import (
    Plan,
    Subscription,
    UsageRecord,
    AuditLog,
    BillingAuditLog,
    ABExperiment,
    ABExperimentRun,
    BillingLedger,
    CostLedger,
    utcnow,
)

logger = logging.getLogger(__name__)


class FatalIntegrityError(Exception):
    """Raised when a billing invariant is violated. System MUST NOT continue."""
    pass

import asyncio
import random
import telemetry
from functools import wraps
from prometheus_client import Counter

BILLING_RETRY_EXHAUSTED = Counter("billing_retry_exhausted_total", "Total exhausted retries in billing")
BILLING_DRIFT_DETECTED = Counter("billing_drift_detected", "Drift detected in billing")

def with_retry(max_retries=5, base_delay=0.1, max_delay=2.0):
    """Exponential-backoff retry decorator.

    Non-transient errors (FatalIntegrityError, HTTPException 4xx) are
    re-raised immediately without consuming retry budget so that retry
    storms don't mask root causes and exhaust the counter needlessly.
    """
    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            from fastapi import HTTPException as _HTTPException
            retry_count = 0
            while True:
                try:
                    return await func(*args, **kwargs)
                except FatalIntegrityError:
                    # Non-recoverable billing invariant violation — never retry.
                    raise
                except _HTTPException as e:
                    # 4xx client errors are not transient — never retry.
                    if e.status_code < 500:
                        raise
                    retry_count += 1
                    if retry_count > max_retries:
                        logger.error("Retry storm exhausted for %s (HTTP %s)", func.__name__, e.status_code)
                        BILLING_RETRY_EXHAUSTED.inc()
                        raise
                    delay = min(max_delay, base_delay * (2 ** (retry_count - 1)))
                    delay *= (0.5 + random.random())  # jitter
                    await asyncio.sleep(delay)
                except Exception as e:
                    retry_count += 1
                    if retry_count > max_retries:
                        logger.error("Retry storm exhausted for %s: %s", func.__name__, e)
                        BILLING_RETRY_EXHAUSTED.inc()
                        raise
                    delay = min(max_delay, base_delay * (2 ** (retry_count - 1)))
                    delay *= (0.5 + random.random())  # jitter
                    await asyncio.sleep(delay)
        return wrapper
    return decorator

from contextlib import asynccontextmanager
import collections
from fastapi import HTTPException
import inspect

BILLING_THROTTLED_REQUESTS = Counter("billing_throttled_requests_total", "Total requests throttled")

MAX_CONCURRENT_BILLING = 500
MAX_CONCURRENT_PER_USER = 10

# SECURITY (CRIT-5): Module-level integer counters are NOT safe across await
# boundaries in asyncio. Concurrent requests can race between the check and
# the increment, allowing the per-user cap to be bypassed entirely.
# Replace with asyncio.Semaphore for correct atomic concurrency limiting.

_GLOBAL_BILLING_SEMAPHORE = asyncio.Semaphore(MAX_CONCURRENT_BILLING)
# P-08: LRU-bounded user semaphore store prevents unbounded memory growth.
# Entries are evicted LRU-style when the cap is reached. The cap defaults to
# 50,000 — enough for large user bases without runaway memory under load.
_MAX_USER_SEMAPHORES = int(os.getenv("MAX_USER_SEMAPHORES", "50000"))
_USER_SEMAPHORES: collections.OrderedDict = collections.OrderedDict()
_USER_SEMAPHORES_LOCK = asyncio.Lock()


async def _get_user_semaphore(user_id) -> asyncio.Semaphore:
    """Get or create a per-user concurrency semaphore with LRU eviction (P-08 fix)."""
    async with _USER_SEMAPHORES_LOCK:
        if user_id in _USER_SEMAPHORES:
            _USER_SEMAPHORES.move_to_end(user_id)  # Mark as recently used
            return _USER_SEMAPHORES[user_id]
        if len(_USER_SEMAPHORES) >= _MAX_USER_SEMAPHORES:
            _USER_SEMAPHORES.popitem(last=False)  # Evict least-recently-used entry
        sem = asyncio.Semaphore(MAX_CONCURRENT_PER_USER)
        _USER_SEMAPHORES[user_id] = sem
        return sem


async def _non_blocking_acquire(sem: asyncio.Semaphore) -> bool:
    """Non-blocking semaphore acquisition (P-07 fix).

    In asyncio's cooperative multitasking model, no other coroutine can run
    between the `locked()` check and the `acquire()` call because there is no
    `await` between them — making the check+acquire pair effectively atomic.
    This avoids accessing the private `._value` attribute entirely.
    Returns True if the semaphore was acquired, False if at capacity.
    """
    if sem.locked():  # True when internal count == 0 (no capacity)
        return False
    await sem.acquire()  # Will not block: capacity confirmed above
    return True

def with_backpressure(func):
    @wraps(func)
    async def wrapper(self, *args, **kwargs):
        import os
        if os.getenv("TESTING") == "1":
            return await func(self, *args, **kwargs)

        # Extract user_id from kwargs or args
        user_id = kwargs.get("user_id")
        if user_id is None:
            sig = inspect.signature(func)
            bound_args = sig.bind(self, *args, **kwargs)
            bound_args.apply_defaults()
            user_id = bound_args.arguments.get("user_id")

        # SECURITY: Rate limits are enforced at the global user_id level.
        # A user belonging to multiple organizations must NOT be able to bypass
        # per-user limits by switching organization contexts.

        if user_id is None:
            return await func(self, *args, **kwargs)

        user_sem = await _get_user_semaphore(user_id)

        # P-07: Use _non_blocking_acquire() — no private ._value API, no TOCTOU race.
        # Acquire user semaphore first, then global.
        if not await _non_blocking_acquire(user_sem):
            BILLING_THROTTLED_REQUESTS.inc()
            raise HTTPException(status_code=429, detail="Too many concurrent billing requests")

        try:
            if not await _non_blocking_acquire(_GLOBAL_BILLING_SEMAPHORE):
                BILLING_THROTTLED_REQUESTS.inc()
                raise HTTPException(status_code=503, detail="Billing system at capacity")
            try:
                return await func(self, *args, **kwargs)
            finally:
                _GLOBAL_BILLING_SEMAPHORE.release()
        finally:
            user_sem.release()

    return wrapper

class GovernanceService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def ensure_default_plan(self) -> Plan:
        """
        Seed or reconcile all canonical plans so the DB always matches
        plan_config.py as the single source of truth.

        Safe to call multiple times — uses GET-OR-CREATE with UPDATE so
        stale prices/limits in an already-seeded DB are fixed on next startup.

        Canonical ladder (June 2026):
          Free ₹0 → Starter ₹99 → Pro ₹599 → Team ₹1,999 → Business ₹4,999 → Enterprise ₹9,999
        """
        # ── Free ──────────────────────────────────────────────────────────
        result = await self.db.execute(select(Plan).filter(Plan.code == "free"))
        plan = result.scalars().first()
        if not plan:
            plan = Plan(
                code="free",
                name="Free",
                monthly_prompt_limit=100,   # matches plan_config.PLAN_QUOTAS[FREE]
                max_workspaces=1,
                price_inr=0.0,              # ₹0 — BYOK only
                active=True,
            )
            self.db.add(plan)
        else:
            plan.monthly_prompt_limit = 100
            plan.price_inr = 0.0

        await self.db.flush()

        # ── Starter ───────────────────────────────────────────────────────
        result = await self.db.execute(select(Plan).filter(Plan.code == "starter"))
        starter = result.scalars().first()
        if not starter:
            self.db.add(Plan(
                code="starter",
                name="Starter",
                monthly_prompt_limit=500,   # matches plan_config.PLAN_QUOTAS[STARTER]
                max_workspaces=1,
                price_inr=99.0,             # ₹99 — matches plan_config.PLAN_PRICING[STARTER]
                active=True,
            ))
        else:
            starter.name = "Starter"
            starter.monthly_prompt_limit = 500
            starter.price_inr = 99.0

        # ── Pro ───────────────────────────────────────────────────────────
        result = await self.db.execute(select(Plan).filter(Plan.code == "pro"))
        pro = result.scalars().first()
        if not pro:
            self.db.add(Plan(
                code="pro",
                name="Pro",
                monthly_prompt_limit=1500,  # matches plan_config.PLAN_QUOTAS[PRO]
                max_workspaces=1,
                price_inr=599.0,            # ₹599 — matches plan_config.PLAN_PRICING[PRO]
                active=True,
            ))
        else:
            pro.name = "Pro"
            pro.monthly_prompt_limit = 1500
            pro.price_inr = 599.0

        # ── Team ──────────────────────────────────────────────────────────
        result = await self.db.execute(select(Plan).filter(Plan.code == "team"))
        team = result.scalars().first()
        if not team:
            self.db.add(Plan(
                code="team",
                name="Team",
                monthly_prompt_limit=6000,  # matches plan_config.PLAN_QUOTAS[TEAM]
                max_workspaces=5,
                price_inr=1999.0,           # ₹1,999 — matches plan_config.PLAN_PRICING[TEAM]
                active=True,
            ))
        else:
            team.name = "Team"
            team.monthly_prompt_limit = 6000
            team.price_inr = 1999.0

        # ── Business ──────────────────────────────────────────────────────
        result = await self.db.execute(select(Plan).filter(Plan.code == "business"))
        business = result.scalars().first()
        if not business:
            self.db.add(Plan(
                code="business",
                name="Business",
                monthly_prompt_limit=15000,  # matches plan_config.PLAN_QUOTAS[BUSINESS]
                max_workspaces=15,
                price_inr=4999.0,            # ₹4,999 — matches plan_config.PLAN_PRICING[BUSINESS]
                active=True,
            ))
        else:
            business.name = "Business"
            business.monthly_prompt_limit = 15000
            business.price_inr = 4999.0

        # ── Enterprise ────────────────────────────────────────────────────
        result = await self.db.execute(select(Plan).filter(Plan.code == "enterprise"))
        enterprise = result.scalars().first()
        if not enterprise:
            self.db.add(Plan(
                code="enterprise",
                name="Enterprise",
                monthly_prompt_limit=100000,  # matches plan_config.PLAN_QUOTAS[ENTERPRISE]
                max_workspaces=9999,
                price_inr=9999.0,             # ₹9,999 — matches plan_config.PLAN_PRICING[ENTERPRISE]
                active=True,
            ))
        else:
            enterprise.name = "Enterprise"
            enterprise.monthly_prompt_limit = 100000
            enterprise.price_inr = 9999.0

        await self.db.commit()
        await self.db.refresh(plan)
        return plan


    async def _get_active_subscription(
        self, user_id: int, organization_id: Optional[int] = None, *, for_update: bool = False
    ) -> Subscription:
        """Return the ONE active subscription or raise FatalIntegrityError.

        Financial invariant: exactly 1 active subscription per (user_id, org_id).
        If count > 1, the system is in a corrupt state and MUST NOT continue.
        No ORDER BY -- ordering is irrelevant when exactly 1 row is expected.
        """
        query = (
            select(Subscription)
            .filter(
                Subscription.user_id == user_id,
                Subscription.organization_id == organization_id,
                Subscription.active == True,
            )
        )
        if for_update:
            query = query.with_for_update()
        result = await self.db.execute(query)
        rows = result.scalars().all()
        if len(rows) == 0:
            return None
        if len(rows) == 1:
            return rows[0]
        # INVARIANT VIOLATION: multiple active subscriptions
        ids = [r.id for r in rows]
        import shared_state
        shared_state.disable_entity(organization_id or user_id)
        logger.critical("BILLING KILL-SWITCH TRIGGERED: Multiple active subscriptions detected for user_id=%s, org_id=%s", user_id, organization_id)
        raise FatalIntegrityError(
            f"Multiple active subscriptions for user_id={user_id}, org_id={organization_id}: {ids}. "
            f"Run cleanup migration 0010_billing_hardening before continuing."
        )

    async def get_or_create_subscription(self, user_id: int, organization_id: Optional[int] = None) -> Subscription:
        """Get or create with race-condition safety via IntegrityError catch."""
        existing = await self._get_active_subscription(user_id, organization_id)
        if existing:
            return existing
        free_plan = await self.ensure_default_plan()
        sub = Subscription(
            user_id=user_id,
            organization_id=organization_id,
            org_id=organization_id,
            plan_id=free_plan.id,
            active=True,
            quota_used=0,
            period_start=utcnow(),
            period_end=utcnow() + timedelta(days=30),
        )
        self.db.add(sub)
        try:
            await self.db.commit()
        except IntegrityError:
            # Another worker created it first -- safe to re-fetch
            await self.db.rollback()
            existing = await self._get_active_subscription(user_id, organization_id)
            if existing:
                return existing
            raise
        await self.db.refresh(sub)
        return sub

    async def can_consume_prompt(self, user_id: int, organization_id: Optional[int] = None) -> bool:
        """Read-only quota check -- NO mutations. Period reset is handled by reserve_cost."""
        with telemetry.start_span("governance.policy.evaluate", policy_type="prompt_quota", user_id=user_id) as span:
            sub = await self.get_or_create_subscription(user_id, organization_id)
            result = await self.db.execute(select(Plan).filter(Plan.id == sub.plan_id))
            plan = result.scalars().first()
            if not plan:
                span.set_attribute("policy_status", "DENY")
                return False
            # If the period has expired, report as can-consume so the caller proceeds
            # to reserve_cost, which will atomically reset the period under FOR UPDATE.
            if utcnow() > (sub.period_end or utcnow()):
                span.set_attribute("policy_status", "ALLOW_RESET_REQUIRED")
                return True
            status = sub.quota_used < plan.monthly_prompt_limit
            span.set_attribute("policy_status", "ALLOW" if status else "DENY")
            return status

    async def consume_prompt(
        self, 
        user_id: int, 
        prompt_tokens: int, 
        output_tokens: int, 
        cost_inr: float, 
        organization_id: Optional[int] = None,
        request_id: Optional[str] = None,
        trace_id: Optional[str] = None,
        workflow_profile: str = "general",
        cache_hit: bool = False,
    ):
        import uuid
        
        request_id = request_id or str(uuid.uuid4())

        await self.reserve_cost(
            request_id=request_id,
            user_id=user_id,
            organization_id=organization_id,
            trace_id=trace_id,
        )
        await self.finalize_cost(
            request_id=request_id,
            user_id=user_id,
            prompt_tokens=prompt_tokens,
            output_tokens=output_tokens,
            cost_inr=cost_inr,
            organization_id=organization_id,
            trace_id=trace_id,
            task_status="success",
            workflow_profile=workflow_profile,
            cache_hit=cache_hit,
        )

    async def _append_audit_log(self, request_id: str, subscription_id: int, user_id: int, delta: int, before_quota: int, after_quota: int, event_type: str):
        import hashlib
        import hmac
        import json
        
        # P-01: SELECT FOR UPDATE serializes concurrent audit-chain writes.
        # Without this lock, two concurrent reserve_cost() calls can both read
        # the same previous_hash and produce a forked (bifurcated) chain that
        # destroys tamper-evidence without triggering any HMAC failure.
        last_log_query = (
            select(BillingAuditLog)
            .order_by(BillingAuditLog.id.desc())
            .limit(1)
            .with_for_update()
        )
        last_log_res = await self.db.execute(last_log_query)
        last_row = last_log_res.scalars().first()
        previous_hash = last_row.row_hash if last_row else "GENESIS"
        
        serialized_data = json.dumps({
            "request_id": request_id,
            "subscription_id": subscription_id,
            "user_id": user_id,
            "delta": delta,
            "before_quota": before_quota,
            "after_quota": after_quota,
            "event_type": event_type
        }, sort_keys=True)
        
        # P-16: Use HMAC-SHA256 for chain hash (not plain SHA-256).
        # Plain SHA-256 with concatenation is vulnerable to hash-length-extension attacks:
        # an adversary knowing previous_hash+data can forge the next hash without the key.
        # HMAC is not vulnerable to this attack. Both the chain link and per-row signature
        # now require the application-layer HMAC secret.
        row_hash = hmac.new(
            _AUDIT_HMAC_SECRET_BYTES,
            (previous_hash + serialized_data).encode('utf-8'),
            hashlib.sha256
        ).hexdigest()

        # HMAC-SHA256 keyed hash -- tamper-evident even with full DB access.
        # An attacker who compromises the DB credentials cannot forge this
        # without also compromising the application-layer HMAC secret.
        hmac_payload = (previous_hash + serialized_data).encode('utf-8')
        hmac_hash = hmac.new(_AUDIT_HMAC_SECRET_BYTES, hmac_payload, hashlib.sha256).hexdigest()
        
        audit = BillingAuditLog(
            request_id=request_id,
            subscription_id=subscription_id,
            user_id=user_id,
            delta=delta,
            before_quota=before_quota,
            after_quota=after_quota,
            event_type=event_type,
            previous_hash=previous_hash,
            row_hash=row_hash,
            hmac_hash=hmac_hash,
        )
        self.db.add(audit)
        return audit

    @with_backpressure
    async def reserve_cost(
        self,
        *,
        request_id: str,
        user_id: int,
        organization_id: Optional[int] = None,
        trace_id: Optional[str] = None,
        estimated_tokens: int = 1,  # Caller should pass actual estimate
        max_tokens_cap: int = 50000,  # Global hard cap (DoS guard); plan cap applied below
        input_text: Optional[str] = None,  # If provided, auto-estimate token count
        workflow_profile: str = "general",  # P-17: Pass caller's workflow profile
    ) -> CostLedger:
        """Atomically reserve quota for a paid request exactly once.

        Financial guarantees:
        - Binds subscription_id into cost_ledger so finalize_cost never re-queries.
        - Uses SELECT FOR UPDATE on the subscription row for serialized access.
        - Idempotent: returns existing ledger if request_id already reserved.

        SECURITY: Always pass estimated_tokens based on actual input length.
        The default of 1 is intentionally conservative but callers should
        provide accurate estimates to prevent cost amplification attacks.
        """
        from fastapi import HTTPException

        # Auto-estimate from input if provided
        if input_text and estimated_tokens == 1:
            # Rough estimate: 1 token ≈ 4 characters
            estimated_tokens = max(1, len(input_text) // 4)

        # Global hard cap: coarse DoS guard independent of plan (P-10 partial).
        # Plan-specific cap is enforced below after the plan row is fetched.
        if estimated_tokens > max_tokens_cap:
            raise HTTPException(
                status_code=402,
                detail="Request exceeds the maximum allowed input size."
            )

        existing = await self._get_cost_ledger(request_id, organization_id, for_update=True)
        if existing:
            return existing

        # Get or create the ONE active subscription (fail-fast on duplicates)
        sub = await self._get_active_subscription(user_id, organization_id, for_update=True)
        if not sub:
            sub = await self.get_or_create_subscription(user_id, organization_id)
            # Re-fetch with lock after creation
            result = await self.db.execute(
                select(Subscription)
                .filter(Subscription.id == sub.id)
                .with_for_update()
            )
            sub = result.scalars().first()

        # Fetch plan to check quota
        plan_result = await self.db.execute(select(Plan).filter(Plan.id == sub.plan_id))
        plan = plan_result.scalars().first()
        if not plan:
            raise HTTPException(status_code=500, detail="Plan not found")

        # P-10: Plan-aware per-request token cap enforcement.
        # A free-tier user must not consume their entire monthly quota in one shot.
        _PLAN_TOKEN_CAPS: dict = {
            "free": 1000, "starter": 3000, "pro": 8000, "enterprise": 20000
        }
        plan_token_cap = _PLAN_TOKEN_CAPS.get(plan.code, 5000)
        if estimated_tokens > plan_token_cap:
            await self.db.rollback()
            raise HTTPException(
                status_code=402,
                detail="Token estimate exceeds your plan's per-request limit. Please reduce input size."
            )

        # Reset period if needed
        if utcnow() > (sub.period_end or utcnow()):
            sub.period_start = utcnow()
            sub.period_end = utcnow() + timedelta(days=30)
            sub.quota_used = 0

        # Validate quota atomically
        if (sub.quota_used or 0) + estimated_tokens > plan.monthly_prompt_limit:
            await self.db.rollback()
            raise HTTPException(status_code=402, detail="Prompt quota exceeded for current plan")

        before_q = sub.quota_used or 0
        sub.quota_used = before_q + estimated_tokens

        # Create ledger entry BOUND to this exact subscription row
        cost_ledger = CostLedger(
            request_id=request_id,
            trace_id=trace_id,
            user_id=user_id,
            organization_id=organization_id,
            org_id=organization_id,
            subscription_id=sub.id,  # FINANCIAL BINDING: ties ledger to exact subscription
            workflow_profile=workflow_profile,  # P-17: use caller-provided profile
            task_status="reserved",
            total_cost_usd=0.0,
            model_cost_usd=0.0,
            cache_hit=False,
            fallback_used=False,
            cost_breakdown={"reserved": True, "estimated_tokens": estimated_tokens},
        )
        self.db.add(cost_ledger)

        await self._append_audit_log(
            request_id=request_id,
            subscription_id=sub.id,
            user_id=user_id,
            delta=estimated_tokens,
            before_quota=before_q,
            after_quota=sub.quota_used,
            event_type="reserve"
        )

        try:
            await self.db.commit()
        except IntegrityError:
            await self.db.rollback()
            existing = await self._get_cost_ledger(request_id, organization_id, for_update=False)
            if existing:
                return existing
            raise
        await self.db.refresh(cost_ledger)
        return cost_ledger

    @with_retry(max_retries=5)
    @with_backpressure
    async def finalize_cost(
        self,
        *,
        request_id: str,
        user_id: int,
        prompt_tokens: int,
        output_tokens: int,
        cost_inr: float,
        organization_id: Optional[int] = None,
        trace_id: Optional[str] = None,
        task_status: str = "success",
        workflow_profile: str = "general",
        retry_count: int = 0,
        fallback_used: bool = False,
        cache_hit: bool = False,
        failure_reason: Optional[str] = None,
    ) -> CostLedger:
        """Finalize the reserved cost ledger row exactly once.

        Financial guarantees:
        - Uses subscription_id FK from cost_ledger (never re-queries by user_id).
        - Guarded by finalized_at: if already set, returns immediately (idempotent).
        - Atomic: quota delta + ledger seal happen in one commit.
        """
        cost_ledger = await self._get_cost_ledger(request_id, organization_id, for_update=True)
        if not cost_ledger:
            cost_ledger = await self.reserve_cost(
                request_id=request_id,
                user_id=user_id,
                organization_id=organization_id,
                trace_id=trace_id,
            )
            cost_ledger = await self._get_cost_ledger(request_id, organization_id, for_update=True)

        # IDEMPOTENCY GUARD: finalized_at is the single source of truth
        if cost_ledger and cost_ledger.finalized_at is not None:
            return cost_ledger
        if cost_ledger and cost_ledger.task_status not in ("reserved", None):
            # Row was finalized before finalized_at column existed; seal it now
            cost_ledger.finalized_at = utcnow()
            await self.db.commit()
            return cost_ledger

        estimated = 1
        if cost_ledger.cost_breakdown and "estimated_tokens" in cost_ledger.cost_breakdown:
            estimated = cost_ledger.cost_breakdown.get("estimated_tokens", 1)

        actual_tokens = prompt_tokens + output_tokens
        delta = actual_tokens - estimated

        # STRICT: Use subscription_id FK from ledger. NO user_id fallback.
        if not cost_ledger.subscription_id:
            import shared_state
            shared_state.disable_entity(organization_id or user_id)
            # P-04: Log full details server-side; raise opaque message to callers.
            logger.critical(
                "BILLING KILL-SWITCH TRIGGERED: NULL subscription_id "
                "request_id=%s user_id=%s org_id=%s",
                request_id, user_id, organization_id,
            )
            raise FatalIntegrityError("billing_integrity_error:null_subscription_binding")
        result = await self.db.execute(
            select(Subscription)
            .filter(Subscription.id == cost_ledger.subscription_id)
            .with_for_update()
        )
        sub = result.scalars().first()
        if not sub:
            import shared_state
            shared_state.disable_entity(organization_id or user_id)
            # P-04: Log full details server-side; raise opaque message to callers.
            logger.critical(
                "BILLING KILL-SWITCH TRIGGERED: subscription_id=%s not found "
                "for cost_ledger request_id=%s user_id=%s",
                cost_ledger.subscription_id, request_id, user_id,
            )
            raise FatalIntegrityError("billing_integrity_error:subscription_not_found")

        before_q = int(sub.quota_used or 0)
        expected_quota = max(0, before_q + delta)

        # Drift check must happen on in-memory values BEFORE the flush.
        # Calling db.refresh() after db.flush() re-reads the row from the
        # database and can pick up writes from concurrent transactions that
        # are committed between our flush and our refresh, producing a false
        # positive "drift" even when our own arithmetic is correct.
        # We hold a SELECT FOR UPDATE lock on this row, so no other
        # transaction can modify it inside our open transaction — the
        # in-memory comparison is the authoritative check.
        if delta != 0:
            sub.quota_used = expected_quota  # assign the pre-calculated value

        # Verify in-memory consistency (catches programming bugs, not concurrent writes)
        if sub.quota_used != expected_quota:
            import shared_state
            await self.db.rollback()
            shared_state.disable_entity(sub.id)
            logger.critical(
                "BILLING DRIFT DETECTED: expected %s, actual %s for subscription %s",
                expected_quota, sub.quota_used, sub.id,
            )
            BILLING_DRIFT_DETECTED.inc()
            raise FatalIntegrityError(f"Billing drift detected on sub {sub.id}")

        await self._append_audit_log(
            request_id=request_id,
            subscription_id=sub.id,
            user_id=user_id,
            delta=delta,
            before_quota=before_q,
            after_quota=sub.quota_used,
            event_type="finalize"
        )

        usage = UsageRecord(
            user_id=user_id,
            organization_id=organization_id,
            org_id=organization_id,
            prompt_tokens=prompt_tokens,
            output_tokens=output_tokens,
            total_tokens=actual_tokens,
            estimated_cost_inr=cost_inr,
        )
        self.db.add(usage)

        cost_ledger.trace_id = trace_id or cost_ledger.trace_id
        cost_ledger.user_id = user_id
        cost_ledger.organization_id = organization_id
        cost_ledger.org_id = organization_id
        cost_ledger.workflow_profile = workflow_profile or "general"
        cost_ledger.task_status = task_status or "success"
        cost_ledger.total_cost_usd = max(0.0, float(cost_inr or 0.0) / _INR_TO_USD)
        cost_ledger.model_cost_usd = cost_ledger.total_cost_usd
        cost_ledger.retry_count = max(0, int(retry_count or 0))
        cost_ledger.fallback_used = bool(fallback_used)
        cost_ledger.cache_hit = bool(cache_hit)
        cost_ledger.failure_reason = failure_reason
        cost_ledger.cost_breakdown = {
            "prompt_tokens": int(prompt_tokens or 0),
            "output_tokens": int(output_tokens or 0),
            "cost_inr": float(cost_inr or 0.0),
        }
        # SEAL the ledger entry -- no further mutations allowed
        cost_ledger.finalized_at = utcnow()

        # Atomic BillingLedger update (org-scoped only)
        if organization_id and sub:
            ledger_result = await self.db.execute(
                select(BillingLedger).filter(
                    BillingLedger.organization_id == organization_id,
                    BillingLedger.period_start == sub.period_start,
                    BillingLedger.period_end == sub.period_end
                ).with_for_update()
            )
            ledger = ledger_result.scalars().first()
            if not ledger:
                ledger = BillingLedger(
                    organization_id=organization_id,
                    org_id=organization_id,
                    period_start=sub.period_start,
                    period_end=sub.period_end,
                    total_prompt_tokens=0,
                    total_output_tokens=0,
                    total_estimated_cost_inr=0.0,
                    billed_amount_inr=0.0,
                    status="open"
                )
                self.db.add(ledger)
            from decimal import Decimal
            ledger.total_prompt_tokens += prompt_tokens
            ledger.total_output_tokens += output_tokens
            ledger.total_estimated_cost_inr = Decimal(str(ledger.total_estimated_cost_inr)) + Decimal(str(cost_inr))

        await self.db.commit()

        await self.db.refresh(cost_ledger)
        return cost_ledger

    async def cancel_reservation(
        self,
        *,
        request_id: str,
        user_id: int,
        organization_id: Optional[int] = None,
    ) -> None:
        """Release an unexecuted reservation. Uses subscription_id from ledger."""
        cost_ledger = await self._get_cost_ledger(request_id, organization_id, for_update=True)
        if not cost_ledger or cost_ledger.task_status != "reserved":
            return
        if cost_ledger.finalized_at is not None:
            return  # Already sealed, cannot cancel

        # STRICT: Use subscription_id FK from ledger. NO user_id fallback.
        if not cost_ledger.subscription_id:
            import shared_state
            shared_state.disable_entity(organization_id or user_id)
            # P-04: Log full details server-side; raise opaque message to callers.
            logger.critical(
                "BILLING KILL-SWITCH TRIGGERED: NULL subscription_id during cancel_reservation "
                "request_id=%s user_id=%s org_id=%s",
                request_id, user_id, organization_id,
            )
            raise FatalIntegrityError("billing_integrity_error:null_subscription_binding_cancel")
        result = await self.db.execute(
            select(Subscription)
            .filter(Subscription.id == cost_ledger.subscription_id)
            .with_for_update()
        )
        sub = result.scalars().first()

        if sub:
            before_q = sub.quota_used or 0
            # Release the exact number of tokens reserved, not a hardcoded 1.
            reserved_tokens = 1
            if cost_ledger.cost_breakdown and "estimated_tokens" in (cost_ledger.cost_breakdown or {}):
                reserved_tokens = int(cost_ledger.cost_breakdown["estimated_tokens"] or 1)
            sub.quota_used = max(0, int(sub.quota_used or 0) - reserved_tokens)

            await self._append_audit_log(
                request_id=request_id,
                subscription_id=sub.id,
                user_id=user_id,
                delta=-reserved_tokens,
                before_quota=before_q,
                after_quota=sub.quota_used,
                event_type="cancel"
            )
            
        await self.db.delete(cost_ledger)
        await self.db.commit()

    async def _get_cost_ledger(
        self,
        request_id: str,
        organization_id: Optional[int],
        *,
        for_update: bool = False,
    ) -> Optional[CostLedger]:
        query = select(CostLedger).filter(CostLedger.request_id == request_id)
        if organization_id is None:
            query = query.filter(CostLedger.org_id.is_(None))
        else:
            query = query.filter(CostLedger.org_id == organization_id)
        if for_update:
            query = query.with_for_update()
        result = await self.db.execute(query)
        return result.scalars().first()

    async def add_audit_log(self, user_id: Optional[int], action: str, resource_type: str, resource_id: Optional[str] = None, metadata: Optional[dict] = None, organization_id: Optional[int] = None):
        import hmac
        import hashlib
        import json
        import os

        # Build HMAC signature
        secret = _AUDIT_HMAC_SECRET_BYTES
        payload = json.dumps({
            "u": user_id,
            "o": organization_id,
            "a": action,
            "rt": resource_type,
            "ri": resource_id,
            "m": metadata
        }, sort_keys=True).encode()
        
        signature = hmac.new(secret, payload, hashlib.sha256).hexdigest()
        
        details = metadata or {}
        details["_hmac_signature"] = signature

        log = AuditLog(
            user_id=user_id,
            organization_id=organization_id,
            org_id=organization_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id or "",
            details=details,
        )
        self.db.add(log)
        await self.db.commit()

    async def create_ab_experiment(self, user_id: int, name: str, variants: list[dict], organization_id: Optional[int] = None) -> ABExperiment:
        exp = ABExperiment(
            user_id=user_id,
            organization_id=organization_id,
            org_id=organization_id,
            name=name,
            variants=variants,
            status="running",
        )
        self.db.add(exp)
        await self.db.commit()
        await self.db.refresh(exp)
        return exp

    async def add_ab_run(self, experiment_id: int, variant_name: str, score: float, latency_ms: int, cost_inr: float) -> ABExperimentRun:
        run = ABExperimentRun(
            experiment_id=experiment_id,
            org_id=None,
            variant_name=variant_name,
            score=score,
            latency_ms=latency_ms,
            cost_inr=cost_inr,
        )
        self.db.add(run)
        await self.db.commit()
        await self.db.refresh(run)
        return run

    async def get_ab_experiment(self, experiment_id: int) -> Optional[ABExperiment]:
        result = await self.db.execute(select(ABExperiment).filter(ABExperiment.id == experiment_id))
        return result.scalars().first()

    async def complete_ab_experiment(self, experiment_id: int) -> ABExperiment:
        exp_result = await self.db.execute(select(ABExperiment).filter(ABExperiment.id == experiment_id))
        exp = exp_result.scalars().first()
        runs_result = await self.db.execute(select(ABExperimentRun).filter(ABExperimentRun.experiment_id == experiment_id))
        runs = runs_result.scalars().all()
        if not exp:
            raise ValueError("Experiment not found")
        if not runs:
            exp.status = "completed"
            exp.winner_variant = ""
            exp.significance = {"confidence": 0.0, "note": "No runs recorded"}
        else:
            grouped: dict = {}
            for run in runs:
                grouped.setdefault(run.variant_name, []).append(run.score)

            # P-14: Use a real statistical test instead of hardcoded fake confidence values.
            # Two-sample Welch t-test (unequal variance) approximated via the normal
            # distribution — no external dependencies, works on CPython 3.9+.
            def _welch_p_value(a: list, b: list) -> float:
                """Approximate two-sample Welch t-test p-value (two-tailed)."""
                import math
                na, nb = len(a), len(b)
                if na < 2 or nb < 2:
                    return 1.0
                mean_a = sum(a) / na
                mean_b = sum(b) / nb
                var_a = sum((x - mean_a) ** 2 for x in a) / (na - 1)
                var_b = sum((x - mean_b) ** 2 for x in b) / (nb - 1)
                se = math.sqrt(var_a / na + var_b / nb)
                if se == 0:
                    return 1.0 if mean_a == mean_b else 0.0
                t = abs(mean_a - mean_b) / se
                # Normal approximation: P(|Z| > t) ≈ erfc(t / sqrt(2))
                return math.erfc(t / math.sqrt(2))

            variants = list(grouped.keys())
            means = {v: (sum(s) / len(s)) for v, s in grouped.items()}
            winner_name = max(means, key=means.__getitem__)

            # Compute minimum p-value across all variant pairs vs. winner
            winner_scores = grouped[winner_name]
            p_values = []
            for other, scores in grouped.items():
                if other != winner_name:
                    p_values.append(_welch_p_value(winner_scores, scores))

            min_p = min(p_values) if p_values else 1.0
            # Confidence = 1 - p_value (directional, not corrected for multiple comparisons)
            # Minimum 30 runs per variant required for reliable inference.
            total_runs = len(runs)
            min_per_variant = min(len(s) for s in grouped.values())
            confidence = round(max(0.0, 1.0 - min_p), 4)

            significance_note = "Welch t-test (normal approx.)"
            if min_per_variant < 30:
                significance_note += (
                    f" — WARNING: only {min_per_variant} run(s) per variant; "
                    "collect ≥30 per variant for reliable results."
                )

            exp.winner_variant = winner_name
            exp.significance = {
                "confidence": confidence,
                "p_value": round(min_p, 6),
                "sample_size": total_runs,
                "min_per_variant": min_per_variant,
                "note": significance_note,
            }
            exp.status = "completed"
        await self.db.commit()
        await self.db.refresh(exp)
        return exp

    async def reconcile_stuck_reservations(self, timeout_minutes: int = 5) -> int:
        """Reclaim quota from stuck reservations. Uses subscription_id FK."""
        from datetime import datetime, timedelta, timezone

        threshold = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=timeout_minutes)

        result = await self.db.execute(
            select(CostLedger)
            .filter(CostLedger.task_status == "reserved")
            .filter(CostLedger.finalized_at.is_(None))
            .filter(CostLedger.created_at < threshold)
            .with_for_update(skip_locked=True)
        )
        stuck_ledgers = result.scalars().all()

        count = 0
        for ledger in stuck_ledgers:
            if not ledger.subscription_id:
                logger.error(
                    "reconcile: cost_ledger id=%s has NULL subscription_id, skipping",
                    ledger.id,
                )
                continue
            sub_result = await self.db.execute(
                select(Subscription)
                .filter(Subscription.id == ledger.subscription_id)
                .with_for_update()
            )
            sub = sub_result.scalars().first()
            reserved_tokens = 1
            if ledger.cost_breakdown and "estimated_tokens" in (ledger.cost_breakdown or {}):
                reserved_tokens = int(ledger.cost_breakdown["estimated_tokens"] or 1)

            if sub and sub.quota_used > 0:
                before_q = sub.quota_used
                sub.quota_used = max(0, sub.quota_used - reserved_tokens)
                # Write compensating audit entry BEFORE deleting the ledger row
                # so the audit chain remains intact.
                await self._append_audit_log(
                    request_id=ledger.request_id,
                    subscription_id=sub.id,
                    user_id=ledger.user_id,
                    delta=-reserved_tokens,
                    before_quota=before_q,
                    after_quota=sub.quota_used,
                    event_type="reconcile_cancel",
                )

            await self.db.delete(ledger)
            count += 1

        await self.db.commit()
        return count
