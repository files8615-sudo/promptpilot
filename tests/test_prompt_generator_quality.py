from main import PromptComposer, PromptEvaluator, PromptRequest, HeuristicPromptAnalyzer


class _NoJudgeLLM:
    def is_openai_available(self) -> bool:
        return False

    def is_groq_available(self) -> bool:
        return False

    def judge_prompt(self, prompt_text, context=None, provider="openai"):
        return None


class _JudgeLLM:
    def is_openai_available(self) -> bool:
        return True

    def is_groq_available(self) -> bool:
        return False

    def judge_prompt(self, prompt_text, context=None, provider="openai"):
        return {
            "score": 9,
            "badge": "Excellent",
            "feedback": "Strong prompt with clear controls.",
            "dimensions": {
                "clarity": 9,
                "specificity": 9,
                "context_completeness": 8,
                "constraint_quality": 9,
                "output_control": 9,
            },
            "top_weaknesses": [],
        }


def test_composed_prompt_contains_required_sections():
    request = PromptRequest(
        raw_prompt="Create onboarding copy for a new B2B SaaS feature launch.",
        audience="product managers",
        output_format="checklist",
        tone="professional",
        domain="saas",
        constraints=["Avoid fluff", "Use measurable outcomes"],
        context_notes=["Feature improves activation for trial users"],
    )
    analysis = HeuristicPromptAnalyzer().analyze(request)
    prompt = PromptComposer().compose_best_prompt(request, analysis)

    required_sections = [
        "Primary objective:",
        "Go-to-market and positioning:",
        "Trade-offs and priorities",
        "Context:",
        "Assumptions to decisions:",
        "Measurable outputs:",
        "Constraints:",
        "Working process:",
        "Quality bar:",
    ]
    for section in required_sections:
        assert section in prompt


def test_evaluator_uses_fast_rule_based_scoring_even_when_judge_llm_exists():
    request = PromptRequest(
        raw_prompt="Draft a customer onboarding sequence.",
        audience="startup founders",
    )
    analysis = HeuristicPromptAnalyzer().analyze(request)
    best_prompt = PromptComposer().compose_best_prompt(request, analysis)
    variants = PromptComposer().compose_variants(best_prompt, request, analysis)

    # Rule-only fallback mode.
    evaluator_fallback = PromptEvaluator(llm_service=_NoJudgeLLM())
    fallback_cards = evaluator_fallback.evaluate_bundle(best_prompt, variants, analysis, request)
    assert all("llm_primary_score" not in card.criterion_scores for card in fallback_cards)

    # Judge availability no longer changes scoring strategy; the bundle stays fast and deterministic.
    evaluator_llm = PromptEvaluator(llm_service=_JudgeLLM())
    llm_cards = evaluator_llm.evaluate_bundle(best_prompt, variants, analysis, request)
    assert all("llm_primary_score" not in card.criterion_scores for card in llm_cards)
    assert all(card.summary.startswith("Rule-based rubric score:") for card in llm_cards)


def test_gtm_intent_adds_missing_fields_when_unfilled():
    request = PromptRequest(
        raw_prompt="Write ad copy for our spring product launch campaign.",
        audience="shoppers",
        context_notes=["Seasonal sale"],
        constraints=["No false claims"],
    )
    analysis = HeuristicPromptAnalyzer().analyze(request)
    assert "competitive context" in " ".join(analysis.missing_fields).lower()
    assert "channel focus" in " ".join(analysis.missing_fields).lower()
    assert "budget or resource" in " ".join(analysis.missing_fields).lower()
    assert "differentiation" in " ".join(analysis.missing_fields).lower()


def test_software_task_does_not_require_gtm_fields():
    request = PromptRequest(raw_prompt="build a REST API in Python")
    analysis = HeuristicPromptAnalyzer().analyze(request)
    joined = " ".join(analysis.missing_fields).lower()
    assert "competitive context" not in joined
    assert "channel focus" not in joined


def test_ui_requirements_included_for_web_context():
    request = PromptRequest(
        raw_prompt="Create an ecommerce website for skincare products.",
        audience="online shoppers",
        output_format="implementation plan",
    )
    analysis = HeuristicPromptAnalyzer().analyze(request)
    prompt = PromptComposer().compose_best_prompt(request, analysis)
    assert "UI Requirements:" in prompt
    assert "Framework: React + Tailwind + shadcn/ui" in prompt


def test_ui_requirements_not_included_for_non_ui_context():
    request = PromptRequest(
        raw_prompt="Write a thank-you email for customers.",
        audience="existing customers",
    )
    analysis = HeuristicPromptAnalyzer().analyze(request)
    prompt = PromptComposer().compose_best_prompt(request, analysis)
    assert "UI Requirements:" not in prompt


def test_ui_requirements_force_include_and_dedupe():
    request = PromptRequest(
        raw_prompt="Improve this prompt.\n\nUI Requirements:\n- Framework: React + Tailwind + shadcn/ui",
        force_ui_requirements=True,
    )
    analysis = HeuristicPromptAnalyzer().analyze(request)
    prompt = PromptComposer().compose_best_prompt(request, analysis)
    assert prompt.count("UI Requirements:") == 1
