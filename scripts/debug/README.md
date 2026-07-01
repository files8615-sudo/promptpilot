# Debug Scripts

These are developer-only diagnostic tools. **Do NOT run in production.**

| Script | Purpose |
|--------|---------|
| debug_ddl.py | Inspect DDL schema state |
| debug_jwt.py | Decode and verify JWT tokens |
| debug_keys.py | Verify API key configuration |
| diag_env.py | Diagnose environment variable setup |
| diag_redis.py | Diagnose Redis connection and state |

All other scripts (fix_*.py, extract_*.py, etc.) are one-off operational
scripts used during development sprints. They are preserved for reference only.
