#!/usr/bin/env python3
"""Generate a valid JWT token from Supabase for load testing.

SECURITY: This script requires all connection parameters to be provided
via environment variables. Hardcoded project references or keys are
not permitted (F-20).
"""

import os
import requests
import sys

# F-20 FIX: No hardcoded default. SUPABASE_URL must be explicitly set.
SUPABASE_URL = os.getenv("SUPABASE_URL", "")
ANON_KEY = os.getenv("SUPABASE_ANON_KEY", os.getenv("VITE_SUPABASE_ANON_KEY", ""))
EMAIL = os.getenv("LOADTEST_EMAIL", "loadtest@example.com")
PASSWORD = os.getenv("LOADTEST_PASSWORD", "")

if not SUPABASE_URL:
    print("✗ Error: SUPABASE_URL environment variable is required. Set it to your Supabase project URL.")
    sys.exit(1)
if not ANON_KEY:
    print("✗ Error: SUPABASE_ANON_KEY or VITE_SUPABASE_ANON_KEY environment variable is required.")
    sys.exit(1)
if not PASSWORD:
    print("✗ Error: LOADTEST_PASSWORD environment variable is required.")
    sys.exit(1)

def get_token():
    headers = {
        "apikey": ANON_KEY,
        "Content-Type": "application/json"
    }
    
    # Try to sign up
    print("[*] Attempting to create/authenticate test user...")
    signup_data = {"email": EMAIL, "password": PASSWORD}
    
    try:
        resp = requests.post(f"{SUPABASE_URL}/auth/v1/signup", json=signup_data, headers=headers, timeout=10)
        
        if resp.status_code == 200:
            result = resp.json()
            print(f"[DEBUG] Signup response: {result}")
            # Try different possible response structures
            if "session" in result and result["session"] and "access_token" in result["session"]:
                token = result["session"]["access_token"]
            elif "access_token" in result:
                token = result["access_token"]
            else:
                print(f"Unexpected response structure: {result}")
                return None
            print(f"✓ Successfully created test user")
            return token
        elif resp.status_code == 422 and "already registered" in resp.text:
            print("[*] User already exists, signing in...")
            signin_data = {"email": EMAIL, "password": PASSWORD}
            resp = requests.post(
                f"{SUPABASE_URL}/auth/v1/token?grant_type=password", 
                json=signin_data, 
                headers=headers, 
                timeout=10
            )
            if resp.status_code == 200:
                result = resp.json()
                token = result["access_token"]
                print(f"✓ Successfully signed in")
                return token
            else:
                print(f"✗ Sign-in failed: {resp.status_code}")
                print(f"Response: {resp.text}")
                return None
        else:
            print(f"✗ Sign-up failed: {resp.status_code}")
            print(f"Response: {resp.text}")
            return None
    except Exception as e:
        print(f"✗ Error: {e}")
        import traceback
        traceback.print_exc()
        return None

if __name__ == "__main__":
    token = get_token()
    if token:
        print(f"\n✓ Token (first 50 chars): {token[:50]}...")
        print(f"\n🎯 Use this bearer token for load testing:")
        print(f"   Bearer {token}")
        print(f"\n📝 Run:")
        print(f'   .\\loadtest\\run_matrix.ps1 -Profile smoke -AuthToken "Bearer {token}"')
        sys.exit(0)
    else:
        print("\n✗ Failed to obtain token")
        sys.exit(1)
