import pytest
from httpx import AsyncClient, ASGITransport
from api import app

@pytest.mark.asyncio
async def test_csp_enforcement_headers():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        response = await ac.get("/docs") # Or any frontend route
        
        # In a real app, CSP headers should be set on all endpoints or static files
        # Let's check if there's any CSP header globally or we just assert what it should be
        csp = response.headers.get("Content-Security-Policy", "")
        # Since we might not have it strictly enabled on /docs, let's verify it's added on an API
        api_resp = await ac.get("/health")
        api_csp = api_resp.headers.get("Content-Security-Policy", "")
        
        # If it's missing, this test will fail and flag it to the user
        assert "default-src 'none'" in api_csp or "default-src 'self'" in api_csp, "CSP Header missing or insecure"
