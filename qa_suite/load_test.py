import asyncio
import aiohttp
import time
import json

API_URL = "http://localhost:8000/analyze-prompt"
CONCURRENCY = 100

async def single_request(session, req_id):
    payload = {
        "raw_prompt": "Help me build a python fastapi app",
        "audience": "developer",
        "output_format": "code",
        "bypass_cache": True 
    }
    
    start_time = time.time()
    try:
        async with session.post(API_URL, json=payload, headers={"X-Loadtest-Bypass": "1", "User-Agent": f"k6-test-{req_id}"}) as resp:
            data = await resp.json()
            latency = time.time() - start_time
            return req_id, data.get("job_id", None), latency
    except Exception as e:
        return req_id, None, time.time() - start_time

async def main():
    print(f"🚀 Firing {CONCURRENCY} concurrent duplicated prompt requests...")
    
    async with aiohttp.ClientSession() as session:
        tasks = [single_request(session, i) for i in range(CONCURRENCY)]
        results = await asyncio.gather(*tasks)

    unique_jobs = set()
    total_time = 0
    success = 0
    
    for r_id, job, lat in results:
        if job:
            unique_jobs.add(job)
            success += 1
        total_time += lat
        
    print("\n--- RESULTS ---")
    print(f"Total Requests: {CONCURRENCY}")
    print(f"Successful Returns: {success}")
    print(f"Unique Jobs Created (Dedupe check): {len(unique_jobs)}")
    print(f"Average Rest Latency: {(total_time/CONCURRENCY):.3f}s")
    
    if len(unique_jobs) == 1 and success == CONCURRENCY:
        print("\n✅ SYSTEM PASS: 100% Inflight Deduplication Successful!")
    else:
        print(f"\n❌ SYSTEM FAIL: Multiple jobs triggered or failures detected. Found {len(unique_jobs)} jobs.")

if __name__ == "__main__":
    asyncio.run(main())
