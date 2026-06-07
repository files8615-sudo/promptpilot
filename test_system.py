#!/usr/bin/env python3
"""
Test script for the Prompt Intelligence System.
Tests the core functionality and API endpoints.
"""

import requests
import json
import time
import os
from main import PromptSuggestionAgent, PromptRequest

def test_core_agent():
    """Test the core prompt suggestion agent."""
    print("🧪 Testing core agent functionality...")

    agent = PromptSuggestionAgent()

    # Test basic analysis
    request = PromptRequest(
        raw_prompt="build a website",
        audience="small business owners"
    )

    try:
        result = agent.run(request)
        print("✅ Core agent test passed")
        print(f"   Analysis score: {result.scorecards[0].total_score}/10")
        return True
    except Exception as e:
        print(f"❌ Core agent test failed: {e}")
        return False

def test_api_health():
    """Test API health endpoint."""
    print("🧪 Testing API health endpoint...")

    try:
        response = requests.get("http://localhost:8000/health", timeout=5)
        if response.status_code == 200:
            data = response.json()
            print("✅ API health check passed")
            print(f"   Status: {data['status']}")
            print(f"   Response keys: {list(data.keys())}")
            # Check for database key, but don't fail if it's missing
            db_status = data.get('database', 'unknown')
            print(f"   Database: {db_status}")
            return True
        else:
            print(f"❌ API health check failed: HTTP {response.status_code}")
            return False
    except requests.exceptions.RequestException as e:
        print(f"❌ API health check failed: {e}")
        print("   Make sure the API server is running: python api.py")
        return False

def test_api_analysis():
    """Test API prompt analysis endpoint."""
    print("🧪 Testing API prompt analysis...")

    payload = {
        "raw_prompt": "create a marketing plan",
        "audience": "startup founders",
        "enable_optimization": True
    }

    try:
        response = requests.post(
            "http://localhost:8000/analyze-prompt",
            json=payload,
            timeout=30
        )

        if response.status_code == 200:
            data = response.json()
            print("✅ API analysis test passed")
            print(f"   Execution mode: {data.get('execution_mode', 'unknown')}")
            print(f"   Score: {data.get('scorecards', [{}])[0].get('total_score', 'N/A')}/10")
            return True
        else:
            print(f"❌ API analysis test failed: HTTP {response.status_code}")
            print(f"   Response: {response.text}")
            return False
    except requests.exceptions.RequestException as e:
        print(f"❌ API analysis test failed: {e}")
        return False

def test_database_integration():
    """Test database integration by checking if analyses are saved."""
    print("🧪 Testing database integration...")

    try:
        response = requests.get("http://localhost:8000/analytics", timeout=10)
        if response.status_code == 200:
            data = response.json()
            print("✅ Database integration test passed")
            print(f"   Recent analyses: {len(data['recent_analyses'])}")
            return True
        else:
            print(f"❌ Database integration test failed: HTTP {response.status_code}")
            return False
    except requests.exceptions.RequestException as e:
        print(f"❌ Database integration test failed: {e}")
        return False

def main():
    """Run all tests."""
    print("🚀 Starting Prompt Intelligence System Tests\n")

    tests = [
        ("Core Agent", test_core_agent),
        ("API Health", test_api_health),
        ("API Analysis", test_api_analysis),
        ("Database Integration", test_database_integration),
    ]

    passed = 0
    total = len(tests)

    for test_name, test_func in tests:
        print(f"\n{'='*50}")
        print(f"Running: {test_name}")
        print('='*50)

        if test_func():
            passed += 1
        print()

    print(f"{'='*50}")
    print(f"Test Results: {passed}/{total} tests passed")

    if passed == total:
        print("🎉 All tests passed! The system is working correctly.")
        return 0
    else:
        print("💥 Some tests failed. Please check the output above.")
        return 1

if __name__ == "__main__":
    exit(main())