import pytest
from fastapi.testclient import TestClient
import json
from services import task_store
from routers import prompts as prompts_router


@pytest.fixture(scope="function")
def deterministic_prompt_queue(monkeypatch, queue_test_doubles):
    pending_payloads: dict[str, dict] = {}

    async def _fake_enqueue_job(queue_name, payload, shard_key=None):
        pending_payloads[payload["job_id"]] = payload

    async def _fake_get_job_state(job_id: str, org_id: int):
        state = await task_store.get_job_state(job_id, org_id)
        if state and state.get("status") == "queued":
            payload = pending_payloads.get(job_id, {})
            request_payload = payload.get("request") or {}
            result = {
                "analysis": {
                    "task_type": "general_assistance",
                    "domain": request_payload.get("domain", "general"),
                    "tone": request_payload.get("tone", "neutral"),
                },
                "best_prompt": f"Deterministic: {request_payload.get('raw_prompt', '')}",
                "cost_estimate": {"estimated_input_tokens": 1, "estimated_output_tokens": 1, "service_usage": {}},
                "debugger_report": {"load_tier": request_payload.get("load_tier", "normal")},
                "scorecards": [{"name": "best", "total_score": 8, "criterion_scores": {}, "summary": "ok"}],
                "model_info": {"provider": request_payload.get("model_provider", "groq"), "model": request_payload.get("model_name", "test-model")},
            }
            await task_store.mark_job_completed(job_id, org_id, result)
            state = await task_store.get_job_state(job_id, org_id)
        return state

    from services.model_gateway import ModelGateway, ModelGatewayResponse, ModelUsage
    async def _mock_call(*args, **kwargs):
        req = kwargs.get("request") or (args[1] if len(args) > 1 else None)
        messages = []
        if req is not None:
            if isinstance(req, dict):
                messages = req.get("messages", [])
            else:
                messages = getattr(req, "messages", [])
        
        is_judge = False
        if messages:
            for msg in messages:
                content = ""
                if isinstance(msg, dict):
                    content = msg.get("content", "")
                elif hasattr(msg, "content"):
                    content = getattr(msg, "content", "")
                elif hasattr(msg, "get"):
                    content = msg.get("content", "")
                
                content_str = str(content).lower()
                if "expert" in content_str or "judge" in content_str or "rubric" in content_str or "clarity" in content_str:
                    is_judge = True
                    break
        
        if is_judge:
            content = '{"clarity": 8, "specificity": 8, "context_completeness": 8, "constraint_quality": 8, "output_control": 8, "reasoning": "Mocked prompt is excellent."}'
        else:
            content = "This is a deterministic mocked LLM response that has more than twenty characters."

        return ModelGatewayResponse(
            provider="groq",
            model="llama3-8b",
            content=content,
            usage=ModelUsage(prompt_tokens=5, completion_tokens=15, total_tokens=20),
            latency_ms=100,
            finish_reason="stop",
            request_id="mock-request-id",
            cost={"cost_usd": 0.0001},
            attempts=[]
        )

    monkeypatch.setattr(ModelGateway, "call", _mock_call)
    monkeypatch.setattr(prompts_router, "enqueue_job", _fake_enqueue_job)
    monkeypatch.setattr(prompts_router, "get_job_state", _fake_get_job_state)
    yield


@pytest.fixture(scope="function")
def auth_headers(monkeypatch):
    async def _fake_verify_token(token: str):
        if token == "valid-test-token":
            return {"sub": "integration-test-user"}
        return None

    monkeypatch.setattr("services.auth_service.verify_token", _fake_verify_token)
    return {"Authorization": "Bearer valid-test-token"}

class TestAuthenticationAPI:
    def test_register_route_disabled(self, client, unique_user):
        """Local auth registration endpoint is intentionally disabled."""
        response = client.post("/auth/register", json=unique_user)
        assert response.status_code == 404

    def test_login_route_disabled(self, client, unique_user):
        """Local auth login endpoint is intentionally disabled."""
        response = client.post(
            "/auth/login",
            json={"username": unique_user["username"], "password": unique_user["password"]},
        )
        assert response.status_code == 404

class TestPromptAnalysisAPI:
    def test_analyze_prompt_unauthenticated(self, client, deterministic_prompt_queue):
        """Prompt analysis now requires authentication."""
        client.app.state.skip_zero_trust = False
        prompt_data = {
            "raw_prompt": "build a website",
            "audience": "small business owners",
            "enable_optimization": False
        }

        response = client.post("/analyze-prompt", json=prompt_data)
        assert response.status_code == 401

    def test_analyze_prompt_authenticated(self, client, deterministic_prompt_queue, auth_headers):
        """Test prompt analysis with authentication."""
        prompt_data = {
            "raw_prompt": "create a marketing plan",
            "audience": "startup founders",
            "enable_optimization": True
        }

        response = client.post(
            "/analyze-prompt",
            json=prompt_data,
            headers=auth_headers,
        )
        print("DEBUG STATUS CODE:", response.status_code)
        try:
            print("DEBUG RESPONSE JSON:", response.json())
        except Exception:
            print("DEBUG RESPONSE TEXT:", response.text)
        assert response.status_code == 200

        data = response.json()
        assert "analysis" in data
        assert "best_prompt" in data
        assert "model_info" in data

    def test_get_user_analyses(self, client, auth_headers):
        """Test getting user-specific analyses."""
        response = client.get(
            "/user/analyses",
            headers=auth_headers,
        )
        assert response.status_code == 200

        data = response.json()
        assert "analyses" in data

    def test_get_user_analyses_unauthenticated(self, client):
        """Test getting user analyses without authentication."""
        client.app.state.skip_zero_trust = False
        response = client.get("/user/analyses")
        assert response.status_code == 401

class TestFeedbackAPI:
    def test_submit_feedback_authenticated(self, client, deterministic_prompt_queue, auth_headers):
        """Test submitting feedback with authentication."""
        # First create an analysis
        prompt_data = {
            "raw_prompt": "test prompt",
            "audience": "testers"
        }
        analysis_response = client.post(
            "/analyze-prompt",
            json=prompt_data,
            headers=auth_headers,
        )
        analysis_data = analysis_response.json()

        # Submit feedback
        feedback_data = {
            "analysis_id": 1,  # This should be extracted from the analysis response
            "rating": 5,
            "feedback_text": "Excellent analysis!",
            "improvement_suggestions": ["Add more examples"]
        }

        response = client.post(
            "/feedback",
            json=feedback_data,
            headers=auth_headers,
        )
        assert response.status_code == 200

        data = response.json()
        assert "feedback_id" in data

class TestAnalyticsAPI:
    def test_get_analytics(self, client, auth_headers):
        """Test getting analytics data."""
        response = client.get("/analytics", headers=auth_headers)
        assert response.status_code == 200

        data = response.json()
        assert "recent_analyses" in data
        assert "analytics" in data
        assert "feedback_stats" in data
        assert "llm_status" in data

    def test_get_user_analytics(self, client, auth_headers):
        """Test getting user-specific analytics."""
        response = client.get(
            "/user/analytics",
            headers=auth_headers,
        )
        assert response.status_code == 200

        data = response.json()
        assert "analytics" in data
        assert "feedback_stats" in data

class TestHealthAPI:
    def test_health_check(self, client, auth_headers):
        """Test health check endpoint (authenticated)."""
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
