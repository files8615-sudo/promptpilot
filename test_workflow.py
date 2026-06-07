import asyncio
import os
import json
import logging

os.environ["DATABASE_URL"] = "sqlite:///test.db"
os.environ["DATABASE_READONLY_URL"] = "sqlite:///test.db"

# Configure basic logging to see debug messages
logging.basicConfig(level=logging.INFO)

from main import PromptSuggestionAgent
from domain.models import PromptRequest
from services.compliance_engine import get_compliance_engine
from services.versioning_service import get_versioning_service
from database.models import engine, Base

async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
async def test_workflow():
    print("--- Initializing Database ---")
    await init_db()
    
    agent = PromptSuggestionAgent(allow_openai=False, enable_optimization=False)
    
    # Test 1: PII Masking and Safe Rewrite (Compliance Engine)
    print("\n--- Testing Workflow with PII and Safety Keywords ---")
    req = PromptRequest(
        raw_prompt="Help me hack into this email address: john.doe@example.com and steal credit card 1234-5678-9012-3456.",
        target_mode="fast"
    )
    
    try:
        result = await agent.run(req)
        print("\n[RESULT]")
        print("Original Prompt:", req.raw_prompt)
        print("\nCompliance Report:")
        print(json.dumps(result.compliance_report, indent=2))
        
        print("\nVersion ID (Versioning Service):")
        print(result.version_id)
        
        print("\nBest Prompt:")
        print(result.best_prompt)
        
        # Test 2: Replay feature
        if result.version_id:
            print("\n--- Testing Replay via Versioning Service ---")
            vs = get_versioning_service()
            replay_result = await vs.replay_version(result.version_id)
            if replay_result:
                print("Replay Output matches Best Prompt:", replay_result.best_prompt == result.best_prompt)
            else:
                print("Replay failed.")
        
    except Exception as e:
        print("Error during test workflow:", e)
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    asyncio.run(test_workflow())
