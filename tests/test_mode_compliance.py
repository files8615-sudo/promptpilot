import asyncio

from main import PromptSuggestionAgent, PromptRequest
from services.evaluator import validate_mode_compliance


def test_fast_mode_compliance_rules():
    passing = "Do this quickly.\n- Step 1\n- Step 2\n- Step 3"
    result_ok = validate_mode_compliance("fast", passing)
    assert result_ok["compliance_passed"] is True

    failing = "# Section\nAssumptions: A and B\n- Step 1\n- Step 2\n- Step 3\n- Step 4"
    result_bad = validate_mode_compliance("fast", failing)
    assert result_bad["compliance_passed"] is False
    assert any("FAST" in rule for rule in result_bad["failed_rules"])


def test_pro_mode_requires_sections_assumptions_and_decision():
    pro_text = """
## Goal
Ship the feature.
## Assumptions
Assumption: API limits remain stable.
## Implementation
Implementation details: add endpoint and schema migration.
## Decision
Decision: use queue-based fanout because burst traffic is expected.
"""
    result = validate_mode_compliance("pro", pro_text)
    assert result["compliance_passed"] is True


def test_architect_mode_rejects_generic_statements():
    text = """
Goal: improve reliability
Assumptions: Assumption A
Decisions: Decision A maps to assumption A because we need stability.
Trade-offs: option X wins because lower latency.
Failure mode: queue backlog
Mitigation: autoscale workers
Success criteria: p95 latency < 200ms
This depends on various factors and best practice.
"""
    result = validate_mode_compliance("architect", text)
    assert result["compliance_passed"] is False
    assert any("generic" in rule.lower() for rule in result["failed_rules"])


def test_hybrid_mode_returns_compliance_metadata():
    agent = PromptSuggestionAgent(allow_openai=False, enable_optimization=False)
    request = PromptRequest(raw_prompt="design backend architecture", target_mode="architect")
    result = asyncio.run(agent.run(request))

    assert result.mode_compliance["mode_effective"] == "architect"
    assert "compliance_passed" in result.mode_compliance
    assert "failed_rules" in result.mode_compliance


def test_auto_fix_and_compression_reports_present():
    agent = PromptSuggestionAgent(allow_openai=False, enable_optimization=False)
    request = PromptRequest(
        raw_prompt="make prompt better",
        target_mode="architect",
        auto_fix_mode=True,
        compression_enabled=True,
        debug_mode=True,
    )
    result = asyncio.run(agent.run(request))
    assert "tokens_before" in result.compression_report
    assert "tokens_after" in result.compression_report
    assert "cost_saved_inr" in result.compression_report
    assert result.auto_fix_report.get("enabled") is True
    assert "final_compliance_score" in result.auto_fix_report
    assert "consistency_pct" in result.predictability_report
    assert result.predictability_report.get("hallucination_risk") in {"low", "medium", "high"}
