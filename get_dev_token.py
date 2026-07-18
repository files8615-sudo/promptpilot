"""
Get a Supabase access token for local dev/testing.
Usage: python get_dev_token.py <email> <password>

If you don't have a user yet, create one at:
https://supabase.com/dashboard/project/tacxcngpqwlwncqwyjhh/auth/users
"""
import sys
import httpx

SUPABASE_URL = "https://tacxcngpqwlwncqwyjhh.supabase.co"
SUPABASE_ANON_KEY = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6InRhY3hjbmdwcXdsd25jcXd5amhoIiwicm9sZSI6ImFub24iLCJpYXQiOjE3NzU3Mzg1ODYsImV4cCI6MjA5MTMxNDU4Nn0.GDgjzyzE4T7iNJ6J1AiGFkBtnoN9scjhP4_35QTY8YI"

def main():
    if len(sys.argv) < 3:
        print("Usage: python get_dev_token.py <email> <password>")
        print()
        print("Example: python get_dev_token.py test@example.com mypassword123")
        sys.exit(1)

    email = sys.argv[1]
    password = sys.argv[2]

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
        print(f"❌ Failed ({resp.status_code}): {resp.text}")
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
