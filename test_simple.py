import pytest
from main import HeuristicPromptAnalyzer, PromptRequest

def test_basic_prompt_analysis():
    """Test basic prompt analysis functionality."""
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
    print("Basic prompt analysis test passed!")

if __name__ == "__main__":
    test_basic_prompt_analysis()
    print("All tests passed!")