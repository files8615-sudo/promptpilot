"""
E2E Multi-Tenant Isolation Tests
Verifies that users cannot access other organizations' data.
"""
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import AsyncSessionLocal, User, Organization, OrganizationMember


@pytest.fixture
async def db():
    async with AsyncSessionLocal() as session:
        yield session


@pytest.fixture
async def two_orgs_with_users(db: AsyncSession):
    """Create two organizations with one user each"""
    org_a = Organization(name="Org A", slug="org-a")
    org_b = Organization(name="Org B", slug="org-b")
    db.add_all([org_a, org_b])
    await db.flush()
    
    user_a = User(username="user-a", email="a@test.com")
    user_b = User(username="user-b", email="b@test.com")
    db.add_all([user_a, user_b])
    await db.flush()
    
    member_a = OrganizationMember(
        organization_id=org_a.id,
        user_id=user_a.id,
        role="admin"
    )
    member_b = OrganizationMember(
        organization_id=org_b.id,
        user_id=user_b.id,
        role="admin"
    )
    db.add_all([member_a, member_b])
    await db.commit()
    
    return {
        "org_a": org_a,
        "org_b": org_b,
        "user_a": user_a,
        "user_b": user_b
    }


@pytest.mark.asyncio
async def test_user_cannot_access_other_org_data(two_orgs_with_users):
    """User A cannot access Org B's analytics, billing, or workspace data"""
    from api import app
    
    fixtures = two_orgs_with_users
    user_a = fixtures["user_a"]
    org_b = fixtures["org_b"]
    
    async with AsyncClient(app=app, base_url="http://test") as client:
        response = await client.get(
            f"/api/organizations/{org_b.id}/analytics",
            headers={"Authorization": f"Bearer test-token-{user_a.id}"}
        )
        assert response.status_code == 403
        
        billing_response = await client.get(
            f"/api/organizations/{org_b.id}/billing/invoices",
            headers={"Authorization": f"Bearer test-token-{user_a.id}"}
        )
        assert billing_response.status_code == 403


@pytest.mark.asyncio
async def test_semantic_cache_tenant_isolation(two_orgs_with_users, db: AsyncSession):
    """Semantic cache entries for Org A should not be returned for Org B"""
    from services.semantic_cache import SemanticCache
    from services.redis_client_wrapper import get_redis_wrapper
    
    fixtures = two_orgs_with_users
    org_a_id = fixtures["org_a"].id
    org_b_id = fixtures["org_b"].id
    
    cache = SemanticCache()
    wrapper = get_redis_wrapper()
    
    if not wrapper.health.is_available:
        pytest.skip("Redis not available")
    
    prompt = "What is the capital of France?"
    response = "Paris"
    
    from services.semantic_cache import _signed_tenant_scope
    scope_a = _signed_tenant_scope(org_a_id)
    scope_b = _signed_tenant_scope(org_b_id)
    
    assert scope_a != scope_b, "Tenant scopes must be different"
    
    # Store cache entry for Org A
    await cache.set(
        prompt=prompt,
        response=response,
        model="gpt-4",
        temperature=0.7,
        tenant_id=org_a_id
    )
    
    # Try to retrieve from Org B - should miss
    cached_for_b = await cache.get(
        prompt=prompt,
        model="gpt-4",
        temperature=0.7,
        tenant_id=org_b_id
    )
    
    assert cached_for_b is None, "Org B should not see Org A's cache"
    
    # Verify Org A can retrieve its own cache
    cached_for_a = await cache.get(
        prompt=prompt,
        model="gpt-4",
        temperature=0.7,
        tenant_id=org_a_id
    )
    
    assert cached_for_a is not None, "Org A should see its own cache"
    assert cached_for_a["response"] == response


@pytest.mark.asyncio
async def test_api_key_cannot_access_other_org_resources(two_orgs_with_users):
    """API key from Org A cannot access Org B's API endpoints"""
    from api import app
    
    fixtures = two_orgs_with_users
    user_a = fixtures["user_a"]
    org_a = fixtures["org_a"]
    org_b = fixtures["org_b"]
    
    # Generate API key for user A in Org A
    import hashlib
    api_key_a = f"test-api-key-{user_a.id}"
    api_key_hash = hashlib.sha256(api_key_a.encode()).hexdigest()
    
    async with AsyncClient(app=app, base_url="http://test") as client:
        # Try to access Org B's prompt history with Org A's key
        response = await client.get(
            f"/api/v1/organizations/{org_b.id}/prompts",
            headers={"X-API-Key": api_key_a}
        )
        assert response.status_code == 403
        
        # Try to create workspace in Org B
        workspace_response = await client.post(
            f"/api/organizations/{org_b.id}/workspaces",
            json={"name": "Malicious Workspace"},
            headers={"X-API-Key": api_key_a}
        )
        assert workspace_response.status_code == 403


@pytest.mark.asyncio
async def test_cross_tenant_sql_injection_prevention(two_orgs_with_users, db: AsyncSession):
    """Verify that SQL injection cannot bypass tenant isolation"""
    from api import app
    
    fixtures = two_orgs_with_users
    user_a = fixtures["user_a"]
    org_b_id = fixtures["org_b"].id
    
    # Attempt SQL injection in organization_id parameter
    malicious_payload = f"1' OR organization_id='{org_b_id}' --"
    
    async with AsyncClient(app=app, base_url="http://test") as client:
        response = await client.get(
            f"/api/organizations/{malicious_payload}/analytics",
            headers={"Authorization": f"Bearer test-token-{user_a.id}"}
        )
        # Should either 400 (invalid ID format) or 403 (not authorized)
        assert response.status_code in (400, 403, 404)
