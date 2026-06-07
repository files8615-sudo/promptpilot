import asyncio
import logging
import os
os.environ["TESTING"] = "1"
logging.basicConfig(level=logging.INFO)
from services.model_gateway import get_model_gateway

async def main():
    try:
        gw = get_model_gateway()
        res = await gw.call_provider(
            provider='groq', 
            model='llama-3.1-8b-instant', 
            messages=[{'role':'user', 'content':'hello'}], 
            max_retries=0
        )
        print("Success:", res)
    except Exception as e:
        if hasattr(e, 'attempts'):
            for att in e.attempts:
                print(f"Attempt: success={att.success}, error_type={att.error_type}, error_message={att.error_message}")
        print('Error:', e)

async def main_byok():
    # Test passing a specific dynamic key
    try:
        gw = get_model_gateway()
        res = await gw.call(
            {
                "messages": [{'role':'user', 'content':'hello'}],
                "model": "llama-3.1-8b-instant",
                "provider": "groq",
                "api_keys": {"groq": "gsk_invalid_dummy_key_just_to_test"}
            }
        )
        print("Success (BYOK):", res)
    except Exception as e:
        if hasattr(e, 'attempts'):
            for att in e.attempts:
                print(f"BYOK Attempt: success={att.success}, error_type={att.error_type}, error_message={att.error_message}")
        print('BYOK Error:', e)

async def run_all():
    await main()
    print("----------------")
    await main_byok()

asyncio.run(run_all())

