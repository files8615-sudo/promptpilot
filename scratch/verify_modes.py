import sys
import os
import asyncio
from unittest.mock import MagicMock

sys.path.append(os.getcwd())

import config
from llm_service import LLMService

def test_auto_detection():
    print("\n--- Testing Complexity Detection ---")
    
    # We need to test the logic directly or through Analyzer
    from services.analyzer import HeuristicPromptAnalyzer
    from domain.models import PromptRequest
    
    analyzer = HeuristicPromptAnalyzer()
    
    prompts = [
        ("Write a poem", "basic"),
        ("Make a React component with tailwind styling", "intermediate"),
        ("Write a script. Must follow constraints: use python 3.10 and return JSON output format.", "advanced"),
        ("Design a system architecture. Ensure deterministic flow and outline all trade-offs and metrics for success.", "expert")
    ]
    
    for pt, expected in prompts:
        req = PromptRequest(raw_prompt=pt)
        complexity = analyzer._detect_complexity_level(pt, req)
        print(f"Prompt: '{pt[:30]}...' -> Detected: {complexity} (Expected: {expected})")
        assert complexity == expected

def test_mode_instructions():
    print("\n--- Testing Target Mode Instructions ---")
    service = LLMService()
    
    modes = ["fast", "smart", "pro", "architect"]
    
    for mode in modes:
        inst = service._enhance_instruction(mode)
        print(f"\nMode [{mode}] snippet:\n{inst[:150]}...")
        if mode == "fast": assert "FAST MODE STRUCTURE" in inst
        if mode == "architect": assert "PRINCIPAL STRUCTURE" in inst

if __name__ == "__main__":
    test_auto_detection()
    test_mode_instructions()
