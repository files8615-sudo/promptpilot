"""Patch api.py to add startup timeouts and diagnostic logging."""
content = open('api.py', 'r', encoding='utf-8').read()

# --- Patch 1: Redis kill-switch — add timeout ---
old1 = (
    "        from shared_state import _load_disabled_entities_from_redis\n"
    "        await _load_disabled_entities_from_redis()\n"
    "        logger.info(\"Kill-switch: disabled_entities loaded from Redis\")\n"
    "    except Exception as _ks_exc:\n"
    "        logger.warning(\"Kill-switch: failed to hydrate from Redis at startup: %s\", _ks_exc)"
)
new1 = (
    "        from shared_state import _load_disabled_entities_from_redis\n"
    "        logger.info(\"STARTUP [0/4]: Connecting to Redis at: %s\",\n"
    "                    (settings.redis_url or \"redis://localhost:6379\").split(\"@\")[-1][:40])\n"
    "        await asyncio.wait_for(_load_disabled_entities_from_redis(), timeout=5.0)\n"
    "        logger.info(\"Kill-switch: disabled_entities loaded from Redis\")\n"
    "    except asyncio.TimeoutError:\n"
    "        logger.warning(\"Kill-switch: Redis timed out after 5s -- continuing without kill-switch. \"\n"
    "                       \"Check REDIS_URL in .env or confirm Redis is running.\")\n"
    "    except Exception as _ks_exc:\n"
    "        logger.warning(\"Kill-switch: failed to hydrate from Redis at startup: %s\", _ks_exc)"
)

if old1 in content:
    content = content.replace(old1, new1, 1)
    print("PATCHED: Redis kill-switch timeout added")
else:
    print("SKIP: Redis section not found (may already be patched)")

open('api.py', 'w', encoding='utf-8').write(content)
print("Done.")
