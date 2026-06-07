from services.prompt_compressor import PromptCompressor


def test_compressor_keeps_original_when_rewrite_is_too_aggressive():
    compressor = PromptCompressor(max_bullets_per_section=1)
    prompt = (
        "Requirements:\n"
        "- Keep the escalation path.\n"
        "- Preserve compliance wording.\n"
        "- Include refund timeline.\n"
        "- Include customer apology.\n"
        "- Include legal disclaimer.\n"
    )

    compressed = compressor.compress(prompt * 8)

    assert isinstance(compressed, str)
    assert "legal disclaimer" in compressed.lower()
    assert "customer apology" in compressed.lower()


def test_compressor_preserves_overflow_bullets_in_merged_summary():
    compressor = PromptCompressor(max_bullets_per_section=2)
    prompt = (
        "These are some things to keep in mind.\n"
        "- Mention the refund window.\n"
        "- Confirm the escalation owner.\n"
        "- Reference the policy article.\n"
        "- State the audit log requirement.\n"
    )

    compressed = compressor.compress(prompt * 4)

    assert isinstance(compressed, str)
    assert "additional preserved requirements" in compressed.lower()
    assert "policy article" in compressed.lower()
    assert "audit log requirement" in compressed.lower()


def test_compressor_returns_string_only():
    compressor = PromptCompressor(max_bullets_per_section=1)
    prompt = "Simple prompt"
    
    result = compressor.compress(prompt)
    
    assert isinstance(result, str)
    assert type(result) is str
