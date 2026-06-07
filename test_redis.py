import asyncio
from dotenv import load_dotenv
load_dotenv()
from shared_state import get_cache_redis_client, get_queue_redis_client, redis_client
async def main():
    print('cache:', get_cache_redis_client())
    print('queue:', get_queue_redis_client())
    print('getattr redis_client:', redis_client)
    
    from services.circuit_breaker import get_circuit_breaker
    cb = get_circuit_breaker('groq', 'llama-3.1-8b-instant')
    r = cb._get_redis()
    print('Circuit Breaker redis instance:', r)
    print('Unavailable for critical check:', cb._redis_unavailable_for_critical_check())

asyncio.run(main())
