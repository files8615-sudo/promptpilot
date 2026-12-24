"""
Get a Supabase access token for local dev/testing.
Usage: python get_dev_token.py <email>

Set SUPABASE_URL and SUPABASE_ANON_KEY for a disposable development project.
This interactive command prints a bearer token. Do not capture its output in logs.
"""
import getpass
import os
import sys
import httpx
from urllib.parse import urlsplit


def main():
    SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    SUPABASE_ANON_KEY = os.getenv("SUPABASE_ANON_KEY", "").strip()
    origin = urlsplit(SUPABASE_URL)
    if not SUPABASE_ANON_KEY or not origin.hostname or not (
        origin.scheme == "https"
        or (origin.scheme == "http" and origin.hostname in {"localhost", "127.0.0.1", "::1"})
    ):
        sys.exit("Configure SUPABASE_URL and SUPABASE_ANON_KEY for local development.")
    if len(sys.argv) != 2:
        print("Usage: python get_dev_token.py <email>")
        print()
        print("Example: python get_dev_token.py test@example.com")
        sys.exit(1)

    email = sys.argv[1]
    password = getpass.getpass("Password: ")

    print(f"Signing in as {email}...")
    resp = httpx.post(
        f"{SUPABASE_URL}/auth/v1/token?grant_type=password",
        headers={
            "apikey": SUPABASE_ANON_KEY,
            "Content-Type": "application/json",
        },
        json={"email": email, "password": password},
        timeout=10,
    )

    if resp.status_code != 200:
        print(f"❌ Failed ({resp.status_code})")
        sys.exit(1)

    data = resp.json()
    token = data.get("access_token")
    print()
    print("✅ Got access token!")
    print()
    print("=" * 60)
    print("ACCESS TOKEN (copy this):")
    print("=" * 60)
    print(token)
    print("=" * 60)
    print()
    print("Next steps:")
    print("1. In VS Code, open Command Palette (Ctrl+Shift+P)")
    print("2. Run: 'PromptPilot: Sign In With Token'")
    print("3. Paste the token above")
    print()
    print(f"Token expires in: {data.get('expires_in', 3600)} seconds")

if __name__ == "__main__":
    main()
