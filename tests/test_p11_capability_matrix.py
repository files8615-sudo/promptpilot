"""
tests/test_p11_capability_matrix.py
─────────────────────────────────────
Tests for P11:
  - Provider Capability Intelligence Matrix
  - Enriched Prompt Optimization Score (5 axes)
  - Enriched ROI Savings Tracker
"""

import pytest
from services.routing.capability_matrix import (
    get_model_capabilities, get_all_capabilities,
    model_meets_requirement, ModelCapabilities,
    get_capability_learner, CAPABILITY_REQUIRED_THRESHOLD,
)
from services.routing.prompt_optimizer import get_prompt_optimizer, PromptEfficiencyResult
from services.routing.savings_tracker import get_savings_tracker, SavingsTracker, LiveSavingsSnapshot


# ─────────────────────────────────────────────────────────────────────────────
# 1. Capability Matrix — Data Coverage
# ─────────────────────────────────────────────────────────────────────────────

class TestCapabilityMatrix:
    """Verify the static capability catalogue is correctly populated."""

    KNOWN_MODELS = [
        ("openai",    "gpt-4o"),
        ("openai",    "gpt-4o-mini"),
        ("anthropic", "claude-3-5-sonnet-20241022"),
        ("anthropic", "claude-3-5-haiku-20241022"),
        ("anthropic", "claude-3-haiku-20240307"),
        ("gemini",    "gemini-1.5-pro"),
        ("gemini",    "gemini-2.0-flash"),
        ("gemini",    "gemini-2.0-flash-lite"),
        ("groq",      "llama-3.1-8b-instant"),
        ("groq",      "llama-3.3-70b-versatile"),
        ("groq",      "mixtral-8x7b-32768"),
        ("minimax",   "MiniMax-Text-01"),
    ]

    def test_all_known_models_have_capabilities(self):
        matrix = get_all_capabilities()
        assert len(matrix) >= 12, "Expected at least 12 models in the capability matrix"

    def test_capability_dimensions_are_valid_range(self):
        matrix = get_all_capabilities()
        for key, caps in matrix.items():
            for dim in [
                "structured_output_reliability",
                "tool_calling_reliability",
                "long_context_robustness",
                "code_edit_fidelity",
                "multilingual_performance",
            ]:
                val = caps[dim]
                assert 0.0 <= val <= 1.0, f"{key} {dim}={val} is out of range"

    def test_fallback_for_unknown_model(self):
        caps = get_model_capabilities("unknown_provider", "unknown_model")
        assert isinstance(caps, ModelCapabilities)
        # Default values should be moderate, not 0
        assert caps.structured_output_reliability > 0

    def test_openai_gpt4o_has_top_tier_tool_calling(self):
        caps = get_model_capabilities("openai", "gpt-4o")
        assert caps.tool_calling_reliability >= 0.95

    def test_anthropic_claude_sonnet_has_best_code_edit(self):
        caps = get_model_capabilities("anthropic", "claude-3-5-sonnet-20241022")
        assert caps.code_edit_fidelity >= 0.95

    def test_gemini_15_pro_has_best_long_context(self):
        caps = get_model_capabilities("gemini", "gemini-1.5-pro")
        assert caps.long_context_robustness >= 0.95

    def test_groq_8b_has_weak_tool_calling(self):
        """Small model should have low tool-calling score."""
        caps = get_model_capabilities("groq", "llama-3.1-8b-instant")
        assert caps.tool_calling_reliability < 0.70


# ─────────────────────────────────────────────────────────────────────────────
# 2. Capability Requirement Filtering
# ─────────────────────────────────────────────────────────────────────────────

class TestCapabilityFiltering:
    """Verify model_meets_requirement correctly applies thresholds."""

    def test_gpt4o_meets_structured_output_threshold(self):
        assert model_meets_requirement("openai", "gpt-4o", "structured_output_reliability", 0.85)

    def test_groq_8b_fails_tool_calling_threshold(self):
        assert not model_meets_requirement("groq", "llama-3.1-8b-instant", "tool_calling_reliability", 0.82)

    def test_gemini_15_pro_meets_long_context_threshold(self):
        assert model_meets_requirement("gemini", "gemini-1.5-pro", "long_context_robustness", 0.85)

    def test_groq_8b_fails_long_context_threshold(self):
        assert not model_meets_requirement("groq", "llama-3.1-8b-instant", "long_context_robustness", 0.85)

    def test_anthropic_sonnet_meets_code_edit_threshold(self):
        assert model_meets_requirement("anthropic", "claude-3-5-sonnet-20241022", "code_edit_fidelity", 0.85)

    def test_unknown_dimension_returns_false(self):
        assert not model_meets_requirement("openai", "gpt-4o", "nonexistent_dim", 0.90)


# ─────────────────────────────────────────────────────────────────────────────
# 3. Capability Learner — Dynamic Degradation
# ─────────────────────────────────────────────────────────────────────────────

class TestCapabilityLearner:
    def setup_method(self):
        from services.routing.capability_matrix import CapabilityLearner
        self.learner = CapabilityLearner()  # fresh instance per test

    def test_score_unchanged_below_min_samples(self):
        """Score should not change until CAPABILITY_MIN_FAIL_SAMPLES are reached."""
        from services.routing.capability_matrix import CAPABILITY_MIN_FAIL_SAMPLES
        baseline = self.learner.get_learned_score("openai", "gpt-4o", "tool_calling_reliability")
        # Record one less than minimum
        for _ in range(CAPABILITY_MIN_FAIL_SAMPLES - 1):
            self.learner.record_capability_failure("openai", "gpt-4o", "tool_calling_reliability")
        after = self.learner.get_learned_score("openai", "gpt-4o", "tool_calling_reliability")
        assert after == baseline, "Score should not degrade until min samples reached"

    def test_score_degrades_after_min_samples(self):
        """Score should decay after sufficient failures."""
        from services.routing.capability_matrix import CAPABILITY_MIN_FAIL_SAMPLES
        baseline = self.learner.get_learned_score("openai", "gpt-4o", "structured_output_reliability")
        for _ in range(CAPABILITY_MIN_FAIL_SAMPLES + 3):
            self.learner.record_capability_failure("openai", "gpt-4o", "structured_output_reliability")
        after = self.learner.get_learned_score("openai", "gpt-4o", "structured_output_reliability")
        assert after < baseline, "Score should degrade after repeated failures"

    def test_score_does_not_drop_below_floor(self):
        """Score must not go below CAPABILITY_FLOOR_RATIO * baseline."""
        from services.routing.capability_matrix import CAPABILITY_FLOOR_RATIO, CAPABILITY_MIN_FAIL_SAMPLES
        baseline = self.learner.get_learned_score("groq", "llama-3.3-70b-versatile", "tool_calling_reliability")
        floor = baseline * CAPABILITY_FLOOR_RATIO
        for _ in range(50):
            self.learner.record_capability_failure("groq", "llama-3.3-70b-versatile", "tool_calling_reliability")
        after = self.learner.get_learned_score("groq", "llama-3.3-70b-versatile", "tool_calling_reliability")
        assert after >= floor - 0.01  # small float tolerance

    def test_metrics_tracks_degraded_dimensions(self):
        from services.routing.capability_matrix import CAPABILITY_MIN_FAIL_SAMPLES
        for _ in range(CAPABILITY_MIN_FAIL_SAMPLES + 1):
            self.learner.record_capability_failure("anthropic", "claude-3-haiku-20240307", "code_edit_fidelity")
        metrics = self.learner.get_metrics()
        assert metrics["degraded_dimensions"] >= 1


# ─────────────────────────────────────────────────────────────────────────────
# 4. Prompt Optimizer — 5 Axes
# ─────────────────────────────────────────────────────────────────────────────

class TestPromptOptimizerFiveAxes:
    def setup_method(self):
        self.opt = get_prompt_optimizer()

    def test_result_has_all_five_axes(self):
        res = self.opt.score_prompt("Summarize this article.")
        assert hasattr(res, "token_efficiency_score")
        assert hasattr(res, "cacheability_score")
        assert hasattr(res, "routing_friendliness_score")
        assert hasattr(res, "ambiguity_score")
        assert hasattr(res, "escalation_probability_score")

    def test_to_dict_has_all_five_keys(self):
        d = self.opt.score_prompt("Extract emails from the text.").to_dict()
        assert "token_efficiency_score" in d
        assert "cacheability_score" in d
        assert "routing_friendliness_score" in d
        assert "ambiguity_score" in d
        assert "escalation_probability_score" in d

    def test_volatile_prompt_low_cacheability(self):
        res = self.opt.score_prompt("What is the latest news today?")
        assert res.cacheability_score <= 60   # 2 volatile terms → 100 - 40 = 60

    def test_clean_prompt_high_cacheability(self):
        res = self.opt.score_prompt("Translate the following text to French: Hello world.")
        assert res.cacheability_score >= 80

    def test_ambiguous_prompt_lower_ambiguity_score(self):
        res = self.opt.score_prompt("Do something kind of like what I maybe want, somehow.")
        assert res.ambiguity_score < 60

    def test_clear_prompt_high_ambiguity_score(self):
        res = self.opt.score_prompt("Extract all email addresses from the following text and return as JSON array.")
        assert res.ambiguity_score >= 75

    def test_complex_prompt_low_escalation_score(self):
        res = self.opt.score_prompt(
            "Write a complete production-ready implementation from scratch with comprehensive enterprise grade architecture."
        )
        assert res.escalation_probability_score < 50

    def test_simple_prompt_high_escalation_score(self):
        res = self.opt.score_prompt("List the planets in our solar system.")
        assert res.escalation_probability_score >= 70

    def test_overall_score_is_weighted_composite(self):
        res = self.opt.score_prompt("Summarize this text in one paragraph.")
        assert 0 <= res.overall_score <= 100

    def test_legacy_verbosity_alias(self):
        res = self.opt.score_prompt("Fix the bug.")
        assert res.verbosity_reduction_score == res.token_efficiency_score

    def test_empty_prompt_all_zeros(self):
        res = self.opt.score_prompt("")
        assert res.overall_score == 0
        assert res.escalation_probability_score == 0


# ─────────────────────────────────────────────────────────────────────────────
# 5. Enriched Savings Tracker
# ─────────────────────────────────────────────────────────────────────────────

class TestEnrichedSavingsTracker:
    def setup_method(self):
        self.tracker = SavingsTracker()  # fresh per test

    def test_initial_snapshot_all_zeros(self):
        snap = self.tracker.get_snapshot()
        assert snap.total_savings_usd == 0.0
        assert snap.escalations_avoided_count == 0
        assert snap.cache_hits_count == 0
        assert snap.total_requests == 0
        assert snap.latency_savings_ms == 0.0

    def test_record_optimization_savings(self):
        self.tracker.record_optimization_savings(1.50)
        self.tracker.record_optimization_savings(0.75)
        snap = self.tracker.get_snapshot()
        assert abs(snap.saved_via_optimization_usd - 2.25) < 0.001

    def test_record_cache_savings_increments_hit_count(self):
        self.tracker.record_cache_savings(0.10, latency_saved_ms=300.0)
        self.tracker.record_cache_savings(0.05, latency_saved_ms=250.0)
        snap = self.tracker.get_snapshot()
        assert snap.cache_hits_count == 2
        assert snap.avoided_via_cache_reuse_usd > 0
        assert snap.latency_savings_ms == 550.0

    def test_record_escalation_prevention_increments_count(self):
        self.tracker.record_escalation_prevention(0.30)
        self.tracker.record_escalation_prevention(0.20)
        snap = self.tracker.get_snapshot()
        assert snap.escalations_avoided_count == 2
        assert abs(snap.avoided_via_escalation_prevention_usd - 0.50) < 0.001

    def test_cache_reuse_pct_calculation(self):
        for _ in range(10):
            self.tracker.record_request()
        for _ in range(4):
            self.tracker.record_cache_savings(0.01)
        snap = self.tracker.get_snapshot()
        assert snap.cache_reuse_pct == 40.0

    def test_cache_reuse_pct_zero_when_no_requests(self):
        snap = self.tracker.get_snapshot()
        assert snap.cache_reuse_pct == 0.0

    def test_total_savings_is_sum_of_all(self):
        self.tracker.record_optimization_savings(1.00)
        self.tracker.record_cache_savings(0.50)
        self.tracker.record_escalation_prevention(0.25)
        snap = self.tracker.get_snapshot()
        assert abs(snap.total_savings_usd - 1.75) < 0.001

    def test_to_dict_has_all_roi_keys(self):
        snap = self.tracker.get_snapshot()
        d = snap.to_dict()
        for key in [
            "total_savings_usd",
            "escalations_avoided_count",
            "cache_hits_count",
            "total_requests",
            "cache_reuse_pct",
            "latency_savings_ms",
            "avg_latency_saving_ms",
        ]:
            assert key in d, f"Missing key: {key}"

    def test_negative_amounts_are_ignored(self):
        self.tracker.record_optimization_savings(-5.0)
        self.tracker.record_cache_savings(-1.0)
        self.tracker.record_escalation_prevention(-2.0)
        snap = self.tracker.get_snapshot()
        assert snap.total_savings_usd == 0.0

    def test_reset_clears_all_counters(self):
        self.tracker.record_optimization_savings(10.0)
        self.tracker.record_cache_savings(5.0)
        self.tracker.record_escalation_prevention(2.0)
        self.tracker.reset_for_test()
        snap = self.tracker.get_snapshot()
        assert snap.total_savings_usd == 0.0
        assert snap.escalations_avoided_count == 0
