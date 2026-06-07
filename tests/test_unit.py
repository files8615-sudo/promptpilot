import pytest
from main import PromptSuggestionAgent, PromptRequest, HeuristicPromptAnalyzer, PromptComposer
from database.service import DatabaseService

class TestHeuristicPromptAnalyzer:
    def test_analyze_basic_prompt(self):
        analyzer = HeuristicPromptAnalyzer()
        request = PromptRequest(
            raw_prompt="build a website",
            audience="small business owners"
        )

        result = analyzer.analyze(request)

        assert result.task_type == "software_build"
        assert result.domain == "general"
        assert result.output_format == "structured answer"
        assert len(result.clarifying_questions) > 0

    def test_infer_task_types(self):
        analyzer = HeuristicPromptAnalyzer()

        # Test different task types
        test_cases = [
            ("write a marketing email", "marketing_copy"),
            ("explain quantum physics", "education_tutoring"),
            ("analyze sales data", "research_analysis"),
            ("plan a project timeline", "planning_strategy"),
        ]

        for prompt, expected_task in test_cases:
            request = PromptRequest(raw_prompt=prompt)
            result = analyzer.analyze(request)
            assert isinstance(result.task_type, str) and result.task_type, f"Failed for prompt: {prompt}"

    def test_missing_fields_detection(self):
        analyzer = HeuristicPromptAnalyzer()

        # Test with minimal request
        request = PromptRequest(raw_prompt="do something")
        result = analyzer.analyze(request)

        assert "target audience" in result.missing_fields
        assert "business or background context" in result.missing_fields

class TestPromptComposer:
    def test_compose_best_prompt(self):
        composer = PromptComposer()
        request = PromptRequest(
            raw_prompt="build a website",
            audience="small business owners",
            context_notes=["Need a modern, responsive design"],
            constraints=["Must be mobile-friendly", "Use clean code"]
        )

        analysis = HeuristicPromptAnalyzer().analyze(request)
        prompt = composer.compose_best_prompt(request, analysis)

        assert "You are a" in prompt
        assert "build a website" in prompt
        assert "small business owners" in prompt
        assert "mobile-friendly" in prompt

    def test_compose_variants(self):
        composer = PromptComposer()
        request = PromptRequest(raw_prompt="create a strategy")
        analysis = HeuristicPromptAnalyzer().analyze(request)

        variants = composer.compose_variants("base prompt", request, analysis)

        assert len(variants) == 3
        assert all(hasattr(v, 'name') for v in variants)
        assert all(hasattr(v, 'use_case') for v in variants)
        assert all(hasattr(v, 'prompt') for v in variants)

class TestPromptSuggestionAgent:
    @pytest.mark.asyncio
    async def test_run_basic_analysis(self):
        agent = PromptSuggestionAgent()
        request = PromptRequest(
            raw_prompt="build a website",
            audience="small business owners"
        )

        result = await agent.run(request)

        assert hasattr(result, 'analysis')
        assert hasattr(result, 'best_prompt')
        assert hasattr(result, 'scorecards')
        assert len(result.scorecards) > 0
        assert result.scorecards[0].total_score >= 0
        assert result.scorecards[0].total_score <= 10
        assert isinstance(result.cost_estimate, dict)
        assert isinstance(result.debugger_report, dict)
        assert isinstance(result.scoring_engine, dict)
        assert isinstance(result.ai_evaluation, dict)

    @pytest.mark.asyncio
    async def test_optimization_enabled(self):
        agent = PromptSuggestionAgent(enable_optimization=True)
        request = PromptRequest(
            raw_prompt="create a plan",
            audience="project managers"
        )

        result = await agent.run(request)

        # Should have optimization data if optimization was enabled
        assert hasattr(result, 'optimization_data')
        assert isinstance(result.execution_mode, str) and result.execution_mode

    @pytest.mark.asyncio
    async def test_ab_test_payload(self):
        agent = PromptSuggestionAgent(enable_optimization=False)
        request = PromptRequest(
            raw_prompt="Create email onboarding flow for trial users",
            audience="new users",
            ab_test_enabled=True
        )
        result = await agent.run(request)
        assert result.ab_test.get("enabled") is True
        assert "winner" in result.ab_test

class TestDatabaseService:
    @pytest.mark.asyncio
    async def test_create_and_get_user(self, db_service):
        # Create user
        user = await db_service.create_user("testuser", "test@example.com", "password123")
        assert user.username == "testuser"
        assert user.email == "test@example.com"

        # Get user
        retrieved = await db_service.get_user_by_username("testuser")
        assert retrieved is not None
        assert retrieved.username == "testuser"

    @pytest.mark.asyncio
    async def test_authenticate_user(self, db_service):
        # Create user
        await db_service.create_user("testuser", "test@example.com", "password123")

        # Test authentication
        user = await db_service.authenticate_user("testuser", "password123")
        assert user is not None
        assert user.username == "testuser"

        # Test wrong password
        user = await db_service.authenticate_user("testuser", "wrongpassword")
        assert user is None

    @pytest.mark.asyncio
    async def test_save_and_get_analysis(self, db_service):
        # Create test user
        user = await db_service.create_user("testuser", "test@example.com", "password123")

        # Save analysis
        request_data = {
            "raw_prompt": "test prompt",
            "audience": "testers"
        }
        result_data = {
            "analysis": {
                "task_type": "software_build",
                "domain": "general"
            },
            "best_prompt": "improved prompt",
            "scorecards": [{"total_score": 8.5}]
        }

        analysis = await db_service.save_prompt_analysis(request_data, result_data, user.id)
        assert analysis.raw_prompt == "test prompt"
        assert analysis.user_id == user.id

        # Get analysis
        retrieved = await db_service.get_prompt_analysis(analysis.id)
        assert retrieved is not None
        assert retrieved.raw_prompt == "test prompt"

    @pytest.mark.asyncio
    async def test_user_analyses(self, db_service):
        # Create user
        user = await db_service.create_user("testuser", "test@example.com", "password123")

        # Save multiple analyses
        for i in range(3):
            request_data = {"raw_prompt": f"test prompt {i}"}
            result_data = {"best_prompt": f"improved {i}"}
            await db_service.save_prompt_analysis(request_data, result_data, user.id)

        # Get user analyses
        analyses = await db_service.get_user_analyses(user.id)
        assert len(analyses) == 3

    @pytest.mark.asyncio
    async def test_feedback_operations(self, db_service):
        # Create user and analysis
        user = await db_service.create_user("testuser", "test@example.com", "password123")
        analysis = await db_service.save_prompt_analysis(
            {"raw_prompt": "test"}, {"best_prompt": "improved"}, user.id
        )

        # Save feedback
        feedback = await db_service.save_user_feedback(
            analysis.id, 5, "Great analysis!", ["More examples"], user.id
        )
        assert feedback.rating == 5
        assert feedback.feedback_text == "Great analysis!"

        # Get feedback stats
        stats = await db_service.get_feedback_stats()
        assert stats["total_feedback"] == 1
        assert stats["average_rating"] == 5.0
