#!/usr/bin/env python3
"""
Test script for the Prompt Intelligence System API.
"""

import requests
import json

def test_api():
    base_url = "http://127.0.0.1:8000"

    # Test health check
    print("Testing health check...")
    try:
        response = requests.get(f"{base_url}/")
        print(f"Status: {response.status_code}")
        print(f"Response: {response.json()}")
    except Exception as e:
        print(f"Error: {e}")
        return

    # Test prompt analysis
    print("\nTesting prompt analysis...")
    test_data = {
        "raw_prompt": "build a mobile app for task management",
        "audience": "product managers",
        "output_format": "project plan",
        "tone": "professional",
        "domain": "software",
        "constraints": ["must be cross-platform", "budget under $50k"],
        "context_notes": ["company has 10 developers", "target users are busy professionals"]
    }

    try:
        response = requests.post(f"{base_url}/analyze-prompt", json=test_data)
        print(f"Status: {response.status_code}")

        if response.status_code == 200:
            result = response.json()
            print(f"Execution mode: {result['execution_mode']}")
            print(f"Task type: {result['analysis']['task_type']}")
            print(f"Domain: {result['analysis']['domain']}")
            print(f"Missing fields: {result['analysis']['missing_fields']}")
            print(f"Best prompt (first 200 chars): {result['best_prompt'][:200]}...")
            print(f"Number of variants: {len(result['variants'])}")
            print(f"Scorecards: {len(result['scorecards'])}")
        else:
            print(f"Error response: {response.text}")

    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    test_api()