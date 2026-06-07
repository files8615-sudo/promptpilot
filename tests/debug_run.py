import pytest
import sys

if __name__ == "__main__":
    with open("pytest_traceback.log", "w", encoding="utf-8") as f:
        # Override sys.stdout to write directly to file
        sys.stdout = f
        sys.stderr = f
        pytest.main(["tests/test_razorpay_webhook.py", "--tb=short", "-v"])
