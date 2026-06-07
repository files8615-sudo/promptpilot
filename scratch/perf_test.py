import requests
import time
import json

def test_performance():
    url = "http://localhost:8000/analyze-prompt"
    payload = {
        "raw_prompt": "Create a high-converting landing page for a new AI writing tool.",
        "audience": "SaaS founders",
        "output_format": "Markdown",
        "model_provider": "groq",
        "model_name": "llama-3.1-8b-instant"
    }
    
    print(f"Sending request to {url}...")
    start_alt = time.perf_counter()
    try:
        response = requests.post(url, json=payload, timeout=60)
        end_alt = time.perf_counter()
        
        print(f"Status Code: {response.status_code}")
        print(f"Total Time: {end_alt - start_alt:.2f} seconds")
        
        if response.status_code == 200:
            data = response.json()
            print(f"Execution Mode: {data.get('execution_mode')}")
            # print(f"Best Prompt length: {len(data.get('best_prompt', ''))}")
        else:
            print(f"Error: {response.text}")
            
    except Exception as e:
        print(f"Request failed: {e}")

if __name__ == "__main__":
    test_performance()
