import asyncio
from services.circuit_breaker import get_circuit_breaker
from shared_state import get_cache_redis_client

async def main():
    cb = get_circuit_breaker('groq', 'llama-3.1-8b-instant')
    r = cb._get_redis()
    print('Redis instance:', r)
    if r:
        try:
            print('Ping:', await r.ping())
        except Exception as e:
            print('Ping error:', e)
    print('Unavailable for critical check:', cb._redis_unavailable_for_critical_check())
    print('State:', await cb._get_state())
    print('Can request:', await cb.can_request())

asyncio.run(main())
