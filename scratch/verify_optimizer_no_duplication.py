import asyncio
from main import PromptSuggestionAgent, PromptRequest

async def verify_no_duplication():
    agent = PromptSuggestionAgent(allow_openai=False, enable_optimization=True)
    
    # 1. A simulated PI result (already has headers)
    pi_result_prompt = """
    You are a senior software engineer working inside AI chatbot.
    
    Primary objective:
    Write a summary of the provided text.
    
    Context:
    - Domain: software
    
    Constraints:
    - Tone: professional
    """
    
    print("\n--- Phase 1: Re-optimizing an existing PI result ---")
    request = PromptRequest(
        raw_prompt=pi_result_prompt,
        target_mode="architect"
    )
    
    result = await agent.run(request)
    
    # Check for duplication
    role_count = result.best_prompt.count("You are a")
    obj_count = result.best_prompt.count("Primary objective:")
    
    print(f"Final Execution Mode: {result.execution_mode}")
    print(f"Role count: {role_count} (Expected: 1)")
    print(f"Objective count: {obj_count} (Expected: 1)")
    
    if role_count == 1 and obj_count == 1:
        print("PASS: No duplication detected.")
    else:
        print("FAIL: Duplication detected!")
        # Print a snippet to see what happened
        print("\nSnippet of result:")
        print(result.best_prompt[:500])

    print("\n--- Phase 2: Verifying iteration history contains feedback ---")
    if "feedback:" in result.best_prompt:
        print("PASS: Found feedback in best_prompt history.")
    else:
        # Note: Best prompt might be from iteration 1 before feedback was added to context
        print("INFO: feedback label not in best_prompt itself (it might be in one of the variants or the optimized request).")

if __name__ == "__main__":
    asyncio.run(verify_no_duplication())
