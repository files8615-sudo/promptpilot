def test_analyze_prompt_requires_authentication(client):
    client.app.state.skip_zero_trust = False
    response = client.post(
        "/analyze-prompt",
        json={
            "raw_prompt": "build a website",
            "audience": "small business owners",
            "enable_optimization": False,
        },
    )
    assert response.status_code == 401
