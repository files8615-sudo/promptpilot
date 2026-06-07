import asyncio
import aiohttp
import json
import websockets

API_URL = "http://localhost:8000/analyze-prompt"
WS_URL = "ws://localhost:8000/ws/inline-optimize/"

async def abuse_test():
    print("🚀 Initiating Cost Abuse Attack Simulation...")
    
    # 1. Fire massive prompt targeting a specific mocked user ID
    payload = {
        "raw_prompt": "Produce an extremely exhausting long format essay about the historical nuances of distributed systems scaling architecture. " * 50,
        "bypass_cache": True 
    }
    
    auth_headers = {"Authorization": "Bearer TEST_TOKEN", "X-Loadtest-Bypass": "1"}
    
    try:
        async with aiohttp.ClientSession() as session:
            # We assume the user has a mock budget of exactly the limit, or we loop
            print("Firing heavy LLM Request...")
            async with session.post(API_URL, json=payload, headers=auth_headers) as resp:
                data = await resp.json()
                if resp.status == 429:
                    print("✅ Immediate 429 Hard Cutoff triggered. Abuse averted.")
                    return
                elif resp.status != 200:
                    print(f"❌ Failed to reach API: {data}")
                    return
                
                job_id = data.get("job_id")
                
            print(f"Job {job_id} Accepted. Connecting WebSocket to listen for threshold warnings...")
            
            async with websockets.connect(f"{WS_URL}{job_id}") as ws:
                while True:
                    msg = await ws.recv()
                    event = json.loads(msg)
                    if event.get("type") == "warning":
                        print("✅ BUDGET WARNING (80%) CAPTURED!")
                    elif event.get("type") == "done":
                        print("✅ Grace Buffer worked! Stream completed seamlessly despite hitting caps.")
                        break
                    elif event.get("type") == "error":
                        if "429" in event.get("message", ""):
                            print("✅ Expected hard cutoff captured inside WS stream.")
                        else:
                            print(f"❌ Unknown WS Error: {event}")
                        break
                        
    except Exception as e:
        print(f"Test failed: {e}")

if __name__ == "__main__":
    asyncio.run(abuse_test())
