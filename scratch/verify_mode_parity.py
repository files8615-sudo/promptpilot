import asyncio
import logging
from main import PromptSuggestionAgent, PromptRequest
from services.analyzer import HeuristicPromptAnalyzer

# Setup logging to see timings
logging.basicConfig(level=logging.INFO)

async def verify_modes():
    agent = PromptSuggestionAgent(allow_openai=False, enable_optimization=True) # Mocking off OpenAI for speed
    
    test_cases = [
        ("write an email", "auto", "smart"), # Simple -> Smart
        ("Design a microservices architecture for a global e-commerce platform with high availability and fault tolerance.", "auto", "architect"), # Complex -> Architect
        ("write a summary", "fast", "fast"), # Explicit Fast
        ("write a summary", "architect", "architect"), # Forced Architect on simple prompt
    ]
    
    for prompt, input_mode, expected_effective_mode in test_cases:
        print(f"\n--- Testing: '{prompt[:30]}...' | Input Mode: {input_mode} ---")
        request = PromptRequest(
            raw_prompt=prompt,
            target_mode=input_mode
        )
        
        result = await agent.run(request)
        
        # Check execution_mode string which contains the mode and iterations
        # Format: f"{effective_mode}_optimized_{iterations}_iterations"
        print(f"Execution Mode: {result.execution_mode}")
        
        if expected_effective_mode in result.execution_mode:
            print(f"PASS: Effective mode contains '{expected_effective_mode}'")
        else:
            print(f"FAIL: Expected '{expected_effective_mode}' in '{result.execution_mode}'")

        if expected_effective_mode == "architect":
            # Check for architectural reasoning block
            if "Architectural reasoning:" in result.best_prompt:
                print("PASS: Found Architectural reasoning block")
            else:
                # Note: In mock/fast runs it might skip the full composer pass if optimized_request is misused, 
                # but agent.run should have used it.
                print("FAIL: Architectural reasoning block NOT found in best_prompt")

if __name__ == "__main__":
    asyncio.run(verify_modes())
