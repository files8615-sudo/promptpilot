"""Manual smoke test against a local API. Importing this module performs no I/O."""

import os

import httpx


def main() -> int:
    token = os.getenv("PROMPTPILOT_TEST_TOKEN", "").strip()
    if not token:
        print("Set PROMPTPILOT_TEST_TOKEN to a disposable local account's access token.")
        return 2

    headers = {"Authorization": f"Bearer {token}"}
    try:
        with httpx.Client(base_url="http://127.0.0.1:8000", headers=headers,
                          trust_env=False, timeout=30) as client:
            subscription = client.get("/user/subscription")
            print("Subscription status", subscription.status_code)
            subscription.raise_for_status()
            response = client.post(
                "/analyze-prompt",
                json={
                    "raw_prompt": "Explain quantum computing",
                    "target_mode": "pro",
                    "enable_optimization": True,
                },
                headers={"Idempotency-Key": os.urandom(16).hex()},
            )
            print("Analysis status", response.status_code)
            response.raise_for_status()
            data = response.json()
            print("Task type", data.get("analysis", {}).get("task_type"))
            print("Optimized prompt length", len(data.get("best_prompt", "")))
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        print("Local smoke test failed", type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
