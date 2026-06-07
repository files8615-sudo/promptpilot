import asyncio
from dotenv import load_dotenv
load_dotenv()
from shared_state import get_cache_redis_client

async def reset_circuits():
    r = get_cache_redis_client()
    if not r:
        print("No redis client")
        return
    keys = await r.keys('circuit:*')
    print("Circuit keys found:", keys)
    if keys:
        await r.delete(*keys)
        print("Deleted", len(keys), "keys.")
    else:
        print("No circuit keys to delete.")

asyncio.run(reset_circuits())
