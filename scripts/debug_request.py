import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# Force non-development env so api.py doesn't load .env.local and override test DB
os.environ['ENV'] = 'production'
os.environ['DOCKER_ENV'] = 'true'
os.environ['DATABASE_URL'] = "sqlite+aiosqlite:///./test_prompt_intelligence.db"
os.environ['SECRET_KEY'] = 'test-secret-key-for-ci-min-32-characters'
os.environ['AUDIT_LOG_HMAC_SECRET'] = 'test-audit-secret-32-bytes-xxxxxxxxxxxx'
os.environ['SUPABASE_URL'] = 'http://localhost/'
os.environ['SUPABASE_JWT_SECRET'] = os.environ['SECRET_KEY']
# Ensure .env not overriding in CI
from api import app
from fastapi.testclient import TestClient
import logging
logging.basicConfig(level=logging.DEBUG)

with TestClient(app) as client:
    r = client.get('/api/billing/plans')
    print('STATUS', r.status_code)
    print('BODY', r.text)
    # Print app startup logs are visible in stdout
