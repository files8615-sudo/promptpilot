import os
from dotenv import load_dotenv

load_dotenv(".env")
load_dotenv(".env.local", override=True)

groq_key = os.getenv("GROQ_API_KEY", "")
db_url = os.getenv("DATABASE_URL", "")
supabase_url = os.getenv("SUPABASE_URL", "NOT SET")

print("=== Environment Diagnostics ===")
print(f"GROQ_API_KEY: present={bool(groq_key)}, is_placeholder={groq_key.startswith('ROTATED')}, len={len(groq_key)}")
print(f"SUPABASE_URL: {supabase_url}")
import urllib.parse
try:
    _parsed = urllib.parse.urlparse(db_url)
    _safe_db_url = _parsed._replace(password="***").geturl() if _parsed.password else db_url
except Exception:
    _safe_db_url = "[parse error]"

print(f"DATABASE_URL uses pooler.supabase: {'pooler.supabase' in db_url}")
print(f"DATABASE_URL: {_safe_db_url}")
