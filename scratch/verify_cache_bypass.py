import httpx
import json
import time

API_BASE_URL = "http://localhost:8000"

def test_cache_bypass():
    payload = {
        "raw_prompt": "Tell me a joke about robots",
        "target_mode": "smart",
        "enable_optimization": True
    }
    
    # 1. Warm up the cache
    print("--- Request 1: Warming up cache ---")
    resp1 = httpx.post(f"{API_BASE_URL}/analyze-prompt", json=payload)
    if resp1.status_code != 200:
        print(f"FAIL: Initial request failed with {resp1.status_code}")
        return
    data1 = resp1.json()
    prompt1 = data1.get("best_prompt")
    print("Received initial response.")

    # 2. Sequential request (should be cached)
    print("\n--- Request 2: Checking for cache hit ---")
    start = time.perf_counter()
    resp2 = httpx.post(f"{API_BASE_URL}/analyze-prompt", json=payload)
    duration2 = time.perf_counter() - start
    data2 = resp2.json()
    print(f"Request took {duration2:.4f}s")
    
    # 3. Bypass request
    print("\n--- Request 3: Testing bypass_cache: True ---")
    payload_bypass = payload.copy()
    payload_bypass["bypass_cache"] = True
    start = time.perf_counter()
    resp3 = httpx.post(f"{API_BASE_URL}/analyze-prompt", json=payload_bypass)
    duration3 = time.perf_counter() - start
    print(f"Bypass request took {duration3:.4f}s")

    if duration3 > duration2 * 2 or duration3 > 0.5:
        print("PASS: Bypass request took significantly longer, indicating fresh processing.")
    else:
        print("FAIL: Bypass request was too fast, might have hit cache.")

if __name__ == "__main__":
    # Ensure backend is running first
    try:
        test_cache_bypass()
    except Exception as e:
        print(f"ERROR: Could not connect to API. Is it running on port 8000? {e}")
