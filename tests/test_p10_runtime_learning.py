"""
tests/test_p10_runtime_learning.py
─────────────────────────────────────
Tests for P10: Runtime Learning Layer, Prompt Intent Classifier,
Adaptive Shadow Sampling, and Passive Dissatisfaction Signals.
"""

import pytest
from services.routing.prompt_intent import (
    get_intent_classifier, PromptIntent, get_specialization_bias
)
from services.routing.runtime_learning import (
    get_runtime_learner, LearningSignal, RuntimeLearner
)
from services.routing.runtime_evaluator import (
    get_runtime_evaluator, OutcomeSignal, ProviderEQSWindow
)


# ─────────────────────────────────────────────────────────────────────────────
# 1. Prompt Intent Classifier
# ─────────────────────────────────────────────────────────────────────────────

class TestPromptIntentClassifier:
    def setup_method(self):
        self.clf = get_intent_classifier()

    def test_coding_intent(self):
        res = self.clf.classify("Write a Python function to reverse a linked list")
        assert res.intent == PromptIntent.CODING
        assert res.confidence > 0.4

    def test_extraction_intent(self):
        res = self.clf.classify("Extract all email addresses from the following text")
        assert res.intent == PromptIntent.EXTRACTION
        assert res.confidence > 0.4

    def test_summarization_intent(self):
        res = self.clf.classify("Summarize this document in three bullet points")
        assert res.intent == PromptIntent.SUMMARIZATION
        assert res.confidence > 0.4

    def test_conversation_intent(self):
        res = self.clf.classify("Hi!")
        assert res.intent == PromptIntent.CONVERSATION

    def test_json_generation_intent(self):
        res = self.clf.classify("Generate a JSON schema for a user profile object")
        assert res.intent == PromptIntent.JSON_GENERATION
        assert res.confidence > 0.4

    def test_long_form_intent(self):
        res = self.clf.classify("Write a comprehensive essay about the history of AI in detail")
        assert res.intent == PromptIntent.LONG_FORM
        assert res.confidence > 0.4

    def test_reasoning_intent(self):
        res = self.clf.classify("Analyze the pros and cons of microservices vs monolithic architecture")
        assert res.intent == PromptIntent.REASONING
        assert res.confidence > 0.4

    def test_empty_prompt(self):
        res = self.clf.classify("")
        assert res.intent == PromptIntent.GENERAL
        assert res.confidence == 0.0

    def test_general_fallback(self):
        res = self.clf.classify("aaabbbccc xyz 123")
        assert res.intent == PromptIntent.GENERAL

    def test_matched_rules_populated(self):
        res = self.clf.classify("Write a Python class with unit tests")
        assert len(res.matched_rules) > 0

    def test_token_estimate(self):
        res = self.clf.classify("Write a function to parse JSON")
        assert res.token_estimate > 0


# ─────────────────────────────────────────────────────────────────────────────
# 2. Provider Specialization Bias
# ─────────────────────────────────────────────────────────────────────────────

class TestSpecializationBias:
    def test_coding_bias_anthropic_higher_than_groq(self):
        anthropic_bias = get_specialization_bias("anthropic", PromptIntent.CODING)
        groq_bias      = get_specialization_bias("groq",      PromptIntent.CODING)
        assert anthropic_bias > groq_bias

    def test_conversation_bias_groq_is_best(self):
        groq_bias      = get_specialization_bias("groq",      PromptIntent.CONVERSATION)
        anthropic_bias = get_specialization_bias("anthropic", PromptIntent.CONVERSATION)
        assert groq_bias > anthropic_bias

    def test_unknown_provider_defaults_to_1(self):
        bias = get_specialization_bias("unknown_provider", PromptIntent.CODING)
        assert bias == 1.0

    def test_general_intent_defaults_to_1(self):
        bias = get_specialization_bias("openai", PromptIntent.GENERAL)
        assert bias == 1.0


# ─────────────────────────────────────────────────────────────────────────────
# 3. Runtime Learning Layer
# ─────────────────────────────────────────────────────────────────────────────

class TestRuntimeLearner:
    def setup_method(self):
        self.learner = RuntimeLearner()  # Fresh instance for each test

    def _make_signal(self, **kwargs):
        defaults = dict(
            tenant_key="tenant1",
            intent=PromptIntent.CODING,
            provider_id="groq",
            success=True,
            cost_usd=0.001,
            latency_ms=500.0,
            had_retry=False,
            latency_slo_ms=2000.0,
        )
        defaults.update(kwargs)
        return LearningSignal(**defaults)

    def test_no_weights_before_min_samples(self):
        """Should return None for contexts with fewer than MIN_SAMPLES"""
        self.learner.record_outcome(self._make_signal())
        result = self.learner.get_dynamic_weights("tenant1", PromptIntent.CODING)
        assert result is None  # only 1 sample, need 10

    def test_weights_available_after_min_samples(self):
        for _ in range(12):
            self.learner.record_outcome(self._make_signal())
        result = self.learner.get_dynamic_weights("tenant1", PromptIntent.CODING)
        assert result is not None
        assert result.sample_count >= 12

    def test_retry_increases_quality_weight(self):
        """Repeated retries should shift weight toward quality."""
        for _ in range(15):
            self.learner.record_outcome(self._make_signal(had_retry=True))
        vec = self.learner.get_dynamic_weights("tenant1", PromptIntent.CODING)
        assert vec is not None
        assert vec.quality_weight > 0.10  # default is 0.10

    def test_slo_miss_increases_latency_weight(self):
        """SLO misses should shift weight toward latency."""
        for _ in range(15):
            self.learner.record_outcome(self._make_signal(latency_ms=5000.0))  # exceeds 2000ms SLO
        vec = self.learner.get_dynamic_weights("tenant1", PromptIntent.CODING)
        assert vec is not None
        assert vec.latency_weight > 0.30  # default is 0.30

    def test_weights_normalize_to_sum_near_one(self):
        for _ in range(15):
            self.learner.record_outcome(self._make_signal())
        vec = self.learner.get_dynamic_weights("tenant1", PromptIntent.CODING)
        total = (vec.cost_weight + vec.latency_weight +
                 vec.reliability_weight + vec.quality_weight)
        assert abs(total - 1.0) < 0.01

    def test_tenant_isolation(self):
        """Different tenants should have independent weight vectors."""
        for _ in range(15):
            self.learner.record_outcome(self._make_signal(tenant_key="A", had_retry=True))
        for _ in range(15):
            self.learner.record_outcome(self._make_signal(tenant_key="B", had_retry=False))
        vec_a = self.learner.get_dynamic_weights("A", PromptIntent.CODING)
        vec_b = self.learner.get_dynamic_weights("B", PromptIntent.CODING)
        assert vec_a is not None and vec_b is not None
        # Tenant A had retries — should have higher quality weight
        assert vec_a.quality_weight > vec_b.quality_weight

    def test_metrics(self):
        for _ in range(5):
            self.learner.record_outcome(self._make_signal())
        m = self.learner.get_metrics()
        assert m["total_signals_processed"] == 5
        assert m["active_contexts"] == 1


# ─────────────────────────────────────────────────────────────────────────────
# 4. Passive Dissatisfaction Signals in EQS
# ─────────────────────────────────────────────────────────────────────────────

class TestPassiveDissatisfaction:
    def test_fast_reformulation_reduces_eqs(self):
        """Quick rephrasing should lower EQS below the same without it."""
        window_no_signal = ProviderEQSWindow("groq", "llama")
        window_with_signal = ProviderEQSWindow("groq", "llama")

        base_signal = OutcomeSignal(
            request_id="r1", provider="groq", model="llama", success=True,
        )
        passive_signal = OutcomeSignal(
            request_id="r2", provider="groq", model="llama", success=True,
            time_to_next_prompt_s=8.0,           # < 20s threshold
            prompt_reformulation_similarity=0.90, # > 0.75 threshold
        )

        for _ in range(10):
            window_no_signal.push(base_signal)
            window_with_signal.push(passive_signal)

        eqs_clean   = window_no_signal.compute_eqs().eqs
        eqs_passive = window_with_signal.compute_eqs().eqs

        assert eqs_passive < eqs_clean, "Passive dissatisfaction should lower EQS"

    def test_response_copied_increases_eqs(self):
        """Response copies should raise EQS above baseline."""
        window_base = ProviderEQSWindow("openai", "gpt-4o-mini")
        window_copy = ProviderEQSWindow("openai", "gpt-4o-mini")

        for _ in range(10):
            window_base.push(OutcomeSignal(
                request_id="r1", provider="openai", model="gpt-4o-mini", success=True,
            ))
            window_copy.push(OutcomeSignal(
                request_id="r2", provider="openai", model="gpt-4o-mini", success=True,
                response_copied=True,
            ))

        assert window_copy.compute_eqs().eqs > window_base.compute_eqs().eqs
