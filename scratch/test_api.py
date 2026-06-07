import requests
import json

def test():
    url = "http://localhost:8000/analyze-prompt"
    payload = {
        "raw_prompt": "write a summary of this text",
        "audience": "general"
    }
    try:
        response = requests.post(url, json=payload)
        print(f"Status: {response.status_code}")
        print(f"Response: {json.dumps(response.json(), indent=2)}")
    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    test()
