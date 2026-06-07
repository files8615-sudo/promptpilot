import urllib.request
import urllib.error
import json

url = "http://localhost:8001/v2/jobs/analyze"

# 1. Test POST request
payload = {"raw_prompt": "Hello this is a test prompt with at least five characters"}
data = json.dumps(payload).encode('utf-8')

req = urllib.request.Request(
    url,
    method="POST",
    data=data,
    headers={
        "Origin": "http://localhost:5173",
        "Content-Type": "application/json",
        "X-Loadtest-Bypass": "1",
        "Idempotency-Key": "test-key-12345",
    }
)

try:
    with urllib.request.urlopen(req) as response:
        print("POST Request with X-Loadtest-Bypass Success:")
        print("  Status:", response.status)
        print("  Headers:")
        for k, v in response.headers.items():
            print(f"    {k}: {v}")
        print("  Body:", response.read().decode('utf-8', errors='ignore'))
except urllib.error.HTTPError as e:
    print("POST Request with X-Loadtest-Bypass Failed:")
    print("  Status:", e.code)
    print("  Headers:")
    for k, v in e.headers.items():
        print(f"    {k}: {v}")
    print("  Body:", e.read().decode('utf-8', errors='ignore'))
except Exception as e:
    print("POST Request Error:", e)

# 2. Test POST request WITHOUT X-Loadtest-Bypass
req_no_bypass = urllib.request.Request(
    url,
    method="POST",
    data=data,
    headers={
        "Origin": "http://localhost:5173",
        "Content-Type": "application/json",
        "Idempotency-Key": "test-key-123456",
    }
)

try:
    with urllib.request.urlopen(req_no_bypass) as response:
        print("\nPOST Request without X-Loadtest-Bypass Success:")
        print("  Status:", response.status)
        print("  Headers:")
        for k, v in response.headers.items():
            print(f"    {k}: {v}")
        print("  Body:", response.read().decode('utf-8', errors='ignore'))
except urllib.error.HTTPError as e:
    print("\nPOST Request without X-Loadtest-Bypass Failed:")
    print("  Status:", e.code)
    print("  Headers:")
    for k, v in e.headers.items():
        print(f"    {k}: {v}")
    print("  Body:", e.read().decode('utf-8', errors='ignore'))
except Exception as e:
    print("\nPOST Request Error:", e)
