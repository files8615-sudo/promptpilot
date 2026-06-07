import asyncio

from api import app
from database.models import ABExperiment, AsyncSessionLocal, Organization, OrganizationMember, Plan, User
from routers import ab_tests as ab_tests_router
from routers import billing as billing_router
from routers import jobs as jobs_router
from routers import prompts as prompts_router
from services import task_store


async def _seed_user(*, username: str, email: str) -> User:
    async with AsyncSessionLocal() as db:
        user = User(username=username, email=email, hashed_password="hashed")
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return user


async def _seed_org(*, owner_user_id: int, member_user_id: int | None = None) -> Organization:
    async with AsyncSessionLocal() as db:
        org = Organization(name="Authz Org", owner_user_id=owner_user_id)
        db.add(org)
        await db.commit()
        await db.refresh(org)
        db.add(OrganizationMember(user_id=owner_user_id, organization_id=org.id, role="owner"))
        if member_user_id is not None:
            db.add(OrganizationMember(user_id=member_user_id, organization_id=org.id, role="member"))
        await db.commit()
        return org


async def _seed_plan(*, code: str, name: str, price_inr: float) -> Plan:
    async with AsyncSessionLocal() as db:
        plan = Plan(code=code, name=name, monthly_prompt_limit=1000, price_inr=price_inr, active=True)
        db.add(plan)
        await db.commit()
        await db.refresh(plan)
        return plan


async def _seed_experiment(*, user_id: int) -> ABExperiment:
    async with AsyncSessionLocal() as db:
        experiment = ABExperiment(user_id=user_id, name="Authz Experiment", variants=[{"name": "A"}], status="running")
        db.add(experiment)
        await db.commit()
        await db.refresh(experiment)
        return experiment


def test_billing_simulate_success_is_blocked(client, monkeypatch):
    user = asyncio.run(_seed_user(username="billing-owner", email="billing-owner@example.com"))
    asyncio.run(_seed_plan(code="authz-pro", name="Authz Pro", price_inr=999.0))

    app.dependency_overrides[billing_router.get_current_user_id] = lambda: user.id
    
    from dependencies import require_mfa
    app.dependency_overrides[require_mfa] = lambda: {"mfa_verified": True}

    from middleware import tenant_rbac
    async def mock_get_tenant(*args, **kwargs): return user.id
    monkeypatch.setattr(tenant_rbac, "get_tenant_from_request", mock_get_tenant)

    try:
        response = client.post(
            "/api/billing/checkout-session",
            json={"provider": "razorpay", "plan_code": "authz-pro", "simulate_success": True},
            headers={"Authorization": "Bearer test-token", "Idempotency-Key": "test-123"}
        )
    finally:
        app.dependency_overrides.pop(billing_router.get_current_user_id, None)
        app.dependency_overrides.pop(require_mfa, None)

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "Simulated billing upgrades are disabled."


def test_jobs_status_requires_owner_match(client, queue_test_doubles, monkeypatch):
    asyncio.run(task_store.mark_job_queued("owned-job", "fast", requested_by="owner-sub", org_id=999))

    app.dependency_overrides[jobs_router.get_current_user_required] = lambda: "other-sub"
    
    from middleware import tenant_rbac
    async def mock_get_tenant(*args, **kwargs): return 999
    monkeypatch.setattr(tenant_rbac, "get_tenant_from_request", mock_get_tenant)

    try:
        response = client.get("/v2/jobs/owned-job", headers={"Authorization": "Bearer test-token", "X-Org-ID": "999"})
    finally:
        app.dependency_overrides.pop(jobs_router.get_current_user_required, None)

    assert response.status_code in {403, 404}


def test_ab_report_requires_experiment_owner(client, monkeypatch):
    owner = asyncio.run(_seed_user(username="ab-owner", email="ab-owner@example.com"))
    experiment = asyncio.run(_seed_experiment(user_id=owner.id))

    app.dependency_overrides[ab_tests_router.get_current_user_id] = lambda: owner.id + 999
    
    from middleware import tenant_rbac
    async def mock_get_tenant(*args, **kwargs): return owner.id + 999
    monkeypatch.setattr(tenant_rbac, "get_tenant_from_request", mock_get_tenant)

    try:
        response = client.get(f"/api/ab-tests/ab-tests/{experiment.id}/report", headers={"Authorization": "Bearer test-token"})
    finally:
        app.dependency_overrides.pop(ab_tests_router.get_current_user_id, None)

    assert response.status_code == 403
    assert response.json()["detail"] == "Access denied"


def test_prompt_analysis_rejects_unowned_organization(client, monkeypatch):
    user = asyncio.run(_seed_user(username="org-member", email="org-member@example.com"))
    other_owner = asyncio.run(_seed_user(username="org-owner", email="org-owner@example.com"))
    org = asyncio.run(_seed_org(owner_user_id=other_owner.id))

    app.dependency_overrides[prompts_router.get_current_user_optional] = lambda: user.username

    from middleware import tenant_rbac
    async def mock_get_tenant(*args, **kwargs): return user.id
    monkeypatch.setattr(tenant_rbac, "get_tenant_from_request", mock_get_tenant)

    try:
        # ── Billing / cost guards — mocked so this test exercises ORG auth only ──

        from services.wallet_guard import WalletGuard
        async def mock_debit(*args, **kwargs): return True
        monkeypatch.setattr(WalletGuard, "debit", mock_debit)

        from governance_service import GovernanceService
        async def mock_reserve_cost(*args, **kwargs): return None
        monkeypatch.setattr(GovernanceService, "reserve_cost", mock_reserve_cost)

        from services.billing.enforcement import BillingEnforcement, BudgetGateResult
        async def mock_pre_request_check(self, org_id: str, estimated_cost_usd: float):
            return BudgetGateResult(
                allowed=True, status="test_no_redis",
                current_spend_usd=0.0, cap_usd=10_000.0, utilization_pct=0.0,
            )
        monkeypatch.setattr(BillingEnforcement, "pre_request_check", mock_pre_request_check)

        # ── Resolve user-id so RequestLifecycleMiddleware doesn't fall back to
        #    guest provisioning.  The mock JWT sub "test-user-id" doesn't match
        #    UUID/guest/dev-user formats, so resolve_local_user_id_from_sub
        #    returns None → middleware creates guest::ip::testclient → plan="free"
        #    → enforce_plan raises 402 before the org check runs.
        #    We patch every module-level import of the function. ──────────────────

        async def _mock_resolve_uid(_db, _sub):
            return user.id

        import middleware.request_lifecycle as _lifecycle
        import services.policy_engine as _pe
        import services.tenant_context as _tc
        monkeypatch.setattr(_lifecycle, "resolve_local_user_id_from_sub", _mock_resolve_uid)
        monkeypatch.setattr(_pe, "resolve_local_user_id_from_sub", _mock_resolve_uid)
        monkeypatch.setattr(_tc, "resolve_local_user_id_from_sub", _mock_resolve_uid)

        # ── Suppress the free-plan 402 that request_lifecycle raises after
        #    guest provisioning (no longer reachable with the mock above, but
        #    kept as belt-and-suspenders to prevent Redis timeouts in plan
        #    enforcement if any code path is missed). ───────────────────────────

        async def _mock_enforce_plan(*_a, **_kw): return {"allowed": True}
        monkeypatch.setattr(_lifecycle, "enforce_plan", _mock_enforce_plan)

        response = client.post(
            "/analyze-prompt",
            json={
                "raw_prompt": "Design a secure org-scoped workflow",
                "organization_id": org.id,
            },
            headers={"Authorization": "Bearer test-token", "Idempotency-Key": "test-456"},
        )
    finally:
        app.dependency_overrides.pop(prompts_router.get_current_user_optional, None)

    assert response.status_code == 403, f"Expected 403, got {response.status_code}: {response.text}"
    assert response.json()["detail"] == "You do not belong to this organization."
