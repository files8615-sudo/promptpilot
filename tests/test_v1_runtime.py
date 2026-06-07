import pytest
from unittest.mock import AsyncMock, patch
from database.models import User, UserProviderKey
from services.tenant_crypto import encrypt_dek, generate_dek, decrypt_payload
from services.model_gateway import ModelGatewayResponse, ModelUsage

# Mock verify_token payload for the auth client
@pytest.fixture(scope="function")
def auth_headers(monkeypatch):
    async def _fake_verify_token(token: str):
        if token == "valid-test-token":
            return {"sub": "api-test-user"}
        return None

    monkeypatch.setattr("services.auth_service.verify_token", _fake_verify_token)
    monkeypatch.setattr("auth.verify_token", _fake_verify_token)
    return {"Authorization": "Bearer valid-test-token"}

@pytest.fixture(scope="function")
def mock_gateway(monkeypatch):
    async def mock_call(self, request):
        return ModelGatewayResponse(
            provider=request.provider,
            model=request.model,
            content="Mocked LLM completion response",
            usage=ModelUsage(prompt_tokens=10, completion_tokens=15, total_tokens=25),
            latency_ms=100,
            finish_reason="stop",
            request_id="mock-req-id",
            cost={"cost_usd": 0.00005}
        )
    monkeypatch.setattr("services.model_gateway.ModelGateway.call", mock_call)

def test_list_models(client, auth_headers):
    """Test GET /v1/models returns the registered list of models."""
    response = client.get("/v1/models", headers=auth_headers)
    assert response.status_code == 200
    data = response.json()
    assert data["object"] == "list"
    assert len(data["data"]) > 0
    assert data["data"][0]["id"] == "gpt-4o-mini"

def test_keys_management_flow(client, auth_headers):
    """Test BYOK keys CRUD operations and dynamic sk-opt-... platform key generation."""
    # 1. Initially retrieve keys (should generate sk-opt-... developer key)
    response = client.get("/v1/keys", headers=auth_headers)
    assert response.status_code == 200
    data = response.json()
    assert "byok_keys" in data
    assert len(data["byok_keys"]) == 0
    assert data["platform_api_key"].startswith("sk-opt-")

    # 2. Add an OpenAI BYOK key
    payload = {"provider_id": "openai", "api_key": "sk-proj-test1234567890"}
    response = client.post("/v1/keys", json=payload, headers=auth_headers)
    assert response.status_code == 200
    assert response.json()["status"] == "success"

    # 3. Retrieve keys again, verify key is masked
    response = client.get("/v1/keys", headers=auth_headers)
    assert response.status_code == 200
    data = response.json()
    assert len(data["byok_keys"]) == 1
    assert data["byok_keys"][0]["provider_id"] == "openai"
    assert data["byok_keys"][0]["key_preview"] == "sk-p...7890"

    # 4. Add a Google (Gemini) key and verify aliases standardisation
    payload = {"provider_id": "google", "api_key": "AIzaSyTestGeminiKey"}
    response = client.post("/v1/keys", json=payload, headers=auth_headers)
    assert response.status_code == 200

    response = client.get("/v1/keys", headers=auth_headers)
    data = response.json()
    providers = [k["provider_id"] for k in data["byok_keys"]]
    assert "gemini" in providers

    # 5. Delete a key
    response = client.delete("/v1/keys/openai", headers=auth_headers)
    assert response.status_code == 200
    assert response.json()["status"] == "success"

    response = client.get("/v1/keys", headers=auth_headers)
    assert len(response.json()["byok_keys"]) == 1

def test_usage_endpoint(client, auth_headers):
    """Test GET /v1/usage returns usage status."""
    response = client.get("/v1/usage", headers=auth_headers)
    assert response.status_code == 200
    data = response.json()
    assert "plan" in data
    assert "usage" in data
    assert "credits_remaining" in data

def test_chat_completions_flow(client, auth_headers, mock_gateway):
    """Test POST /v1/chat/completions endpoint routing and execution."""
    # Free plan requires BYOK, let's provision an OpenAI key
    key_payload = {"provider_id": "openai", "api_key": "sk-proj-test1234567890"}
    response = client.post("/v1/keys", json=key_payload, headers=auth_headers)
    assert response.status_code == 200

    payload = {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "user", "content": "Hello, this is a test prompt complexity request."}
        ],
        "temperature": 0.7,
        "max_tokens": 100
    }
    response = client.post("/v1/chat/completions", json=payload, headers=auth_headers)
    assert response.status_code == 200
    data = response.json()
    assert data["object"] == "chat.completion"
    assert data["choices"][0]["message"]["content"] == "Mocked LLM completion response"
    assert data["usage"]["total_tokens"] == 25
