import argparse
import uuid
import requests


def assert_status(resp, allowed, label):
    if resp.status_code not in allowed:
        raise RuntimeError(f"{label} failed: {resp.status_code} {resp.text}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://localhost:8000")
    args = parser.parse_args()
    base = args.base_url.rstrip("/")
    timeout = 20

    print("Health check...")
    health = requests.get(f"{base}/health", timeout=timeout)
    assert_status(health, {200}, "Health")

    print("Readiness check...")
    ready = requests.get(f"{base}/ready", timeout=timeout)
    assert_status(ready, {200, 503, 404}, "Readiness")

    seed = uuid.uuid4().hex[:8]
    username = f"smoke_{seed}"
    password = "password123"
    email = f"{username}@example.com"

    print("Register...")
    register = requests.post(
        f"{base}/auth/register",
        json={"username": username, "email": email, "password": password},
        timeout=timeout,
    )
    assert_status(register, {200}, "Register")

    print("Login...")
    login = requests.post(
        f"{base}/auth/login",
        json={"username": username, "password": password},
        timeout=timeout,
    )
    assert_status(login, {200}, "Login")
    token = login.json().get("access_token")
    if not token:
        raise RuntimeError("No access token returned from login.")
    headers = {"Authorization": f"Bearer {token}"}

    print("Analyze prompt...")
    analyze = requests.post(
        f"{base}/analyze-prompt",
        json={
            "raw_prompt": "Create an onboarding email sequence for SaaS users.",
            "audience": "new trial users",
            "tone": "professional",
            "output_format": "checklist",
            "enable_optimization": False,
        },
        headers=headers,
        timeout=timeout,
    )
    assert_status(analyze, {200}, "Analyze")

    print("Analytics...")
    analytics = requests.get(f"{base}/analytics", headers=headers, timeout=timeout)
    assert_status(analytics, {200}, "Analytics")
    recent = analytics.json().get("recent_analyses", [])
    if not recent:
        raise RuntimeError("No recent analysis found for feedback smoke test.")
    analysis_id = recent[0]["id"]

    print("Feedback...")
    feedback = requests.post(
        f"{base}/feedback",
        json={
            "analysis_id": analysis_id,
            "rating": 5,
            "feedback_text": "Smoke test feedback",
            "improvement_suggestions": ["None"],
        },
        headers=headers,
        timeout=timeout,
    )
    assert_status(feedback, {200}, "Feedback")
    print("Smoke tests passed.")


if __name__ == "__main__":
    main()
