import pytest


@pytest.fixture(scope="function")
def auth_headers(monkeypatch):
    async def _fake_verify_token(token: str):
        if token == "valid-test-token":
            return {"sub": "api-test-user"}
        return None

    monkeypatch.setattr("services.auth_service.verify_token", _fake_verify_token)
    return {"Authorization": "Bearer valid-test-token"}


class TestHealthAPI:
    def test_health_check(self, client, auth_headers):
        """Test health check endpoint."""
        response = client.get("/health", headers=auth_headers)
        assert response.status_code == 200

        data = response.json()
        assert "status" in data
        assert "service" in data
        assert "database" in data
        assert "version" in data


class TestRootAPI:
    def test_root_endpoint(self, client):
        """Test root endpoint."""
        response = client.get("/")
        assert response.status_code == 200

        data = response.json()
        assert "message" in data
        assert "version" in data
        assert "2.1.0" in data["version"]


class TestProtectedEndpoints:
    def test_user_analyses_requires_auth(self, client):
        """Ensure protected endpoints return 401 without token."""
        client.app.state.skip_zero_trust = False
        response = client.get("/user/analyses")
        assert response.status_code == 401

    def test_subscription_requires_auth(self, client):
        client.app.state.skip_zero_trust = False
        response = client.get("/user/subscription")
        assert response.status_code in [401, 403]


class TestAnalyticsAPI:
    def test_analytics_endpoint_unauthenticated(self, client):
        """Analytics endpoint should reject unauthenticated callers."""
        client.app.state.skip_zero_trust = False
        response = client.get("/analytics")
        assert response.status_code == 401

