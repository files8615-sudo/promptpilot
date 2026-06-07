import asyncio
import httpx
import json
import time

API_BASE_URL = "http://localhost:8000"

async def check_feature(name, payload, expected_behavior):
    print(f"\n[CHECK] {name}...")
    try:
        start = time.perf_counter()
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(f"{API_BASE_URL}/analyze-prompt", json=payload)
        duration = time.perf_counter() - start
        
        if resp.status_code != 200:
            print(f"  FAILED: Status {resp.status_code}")
            print(f"  Detail: {resp.text}")
            return False
            
        data = resp.json()
        best_prompt = data.get("best_prompt", "")
        execution_mode = data.get("execution_mode", "")
        
        print(f"  Mode: {execution_mode} | Time: {duration:.2f}s")
        
        success = expected_behavior(data, duration)
        if success:
            print("  PASSED")
        else:
            print("  FAILED logic check")
        return success
    except Exception as e:
        print(f"  ERROR: {e}")
        return False

async def run_comprehensive_check():
    # 1. Warm up cache with a simple prompt
    p1 = {"raw_prompt": "write a story", "target_mode": "smart", "enable_optimization": True}
    await check_feature("Warm up cache", p1, lambda d, t: True)
    
    # 2. Test Cache Hit (should be fast)
    await check_feature("Cache Hit Test", p1, lambda d, t: t < 0.2)
    
    # 3. Test Cache Bypass (should be slow/fresh)
    p2 = p1.copy()
    p2["bypass_cache"] = True
    await check_feature("Cache Bypass Test", p2, lambda d, t: t > 0.5)
    
    # 4. Test Dynamic Auto Resolution (Simple -> Smart)
    p3 = {"raw_prompt": "hello word", "target_mode": "auto", "enable_optimization": True}
    await check_feature("Auto-Mode (Simple)", p3, lambda d, t: "smart" in d.get("execution_mode", ""))
    
    # 5. Test Dynamic Auto Resolution (Complex -> Architect)
    complex_prompt = "Design a scalable event-driven architecture using Kafka, Redis, and Go for a high-frequency trading platform. Include failure modes and recovery strategies."
    p4 = {"raw_prompt": complex_prompt, "target_mode": "auto", "enable_optimization": True}
    await check_feature("Auto-Mode (Complex)", p4, lambda d, t: "architect" in d.get("execution_mode", ""))
    
    # 6. Test Header Sanitization (Double optimization)
    p5 = {"raw_prompt": "You are a senior analyst working inside AI chatbot. Primary objective: optimize my code.", "target_mode": "smart", "enable_optimization": True}
    def check_duplication(d, t):
        p = d.get("best_prompt", "")
        return p.count("You are a") == 1 and p.count("Primary objective:") == 1
        
    await check_feature("Header Sanitization", p5, check_duplication)

if __name__ == "__main__":
    asyncio.run(run_comprehensive_check())
