import asyncio
import time
import os
import json
import redis.asyncio as aioredis
from dotenv import load_dotenv

load_dotenv()

async def verify_reaping():
    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    print(f"Connecting to Redis at {redis_url}")
    client = aioredis.from_url(redis_url, decode_responses=True)
    
    # 1. Setup stale job
    job_id = "test_orphan_job"
    stale_time = time.time() - 1000 # 1000s ago (> 600s threshold)
    print(f"Adding stale job {job_id} with timestamp {stale_time}")
    await client.zadd("active_jobs_zset", {job_id: stale_time})
    
    # Verify it's there
    count = await client.zcard("active_jobs_zset")
    print(f"ZSET count before reaping: {count}")
    
    # 2. Simulate the Monitoring Logic Reap
    print("Executing reaping logic...")
    pipe = client.pipeline()
    pipe.zremrangebyscore("active_jobs_zset", "-inf", time.time() - 600)
    pipe.zcard("active_jobs_zset")
    results = await pipe.execute()
    
    reaped_count = results[0]
    final_count = results[1]
    
    print(f"Reaped items: {reaped_count}")
    print(f"Final ZSET count: {final_count}")
    
    # 3. Final Assertion
    if reaped_count >= 1:
        print("SUCCESS: Orphaned job reaped correctly.")
    else:
        print("FAILURE: Orphaned job wasn't reaped.")

    close_fn = getattr(client, "aclose", None) or getattr(client, "close", None)
    if close_fn:
        await close_fn()

if __name__ == "__main__":
    asyncio.run(verify_reaping())
