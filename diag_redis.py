import os
import shared_state
import asyncio

async def diag():
    import urllib.parse
    for var in ('REDIS_URL', 'REDIS_QUEUE_URL'):
        raw = os.getenv(var, "")
        try:
            parsed = urllib.parse.urlparse(raw)
            safe = parsed._replace(password="***").geturl() if parsed.password else raw
        except Exception:
            safe = "[parse error]"
        print(f"ENV {var}: {safe}")
    
    client = shared_state.get_queue_redis_client()
    if client:
        print(f"Client type: {type(client)}")
        kwargs = client.connection_pool.connection_kwargs.copy()
        if 'password' in kwargs:
            kwargs['password'] = '***'
        print(f"Connection pool kwargs: {kwargs}")
    else:
        print("Client is None")

if __name__ == "__main__":
    asyncio.run(diag())
