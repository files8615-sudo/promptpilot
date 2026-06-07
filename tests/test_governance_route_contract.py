from api import app


def test_governance_routes_are_mounted_once_under_api_prefix():
    paths = {route.path for route in app.routes}
    expected_paths = {
        "/api/governance/overview",
        "/api/governance/requests",
        "/api/governance/request/{request_id}",
        "/api/governance/metrics/overview",
        "/api/governance/cache/insights",
        "/api/governance/routing/status",
        "/api/governance/safety/events",
        "/api/governance/reliability/dlq",
        "/api/governance/cost/usage",
        "/api/governance/learning/drift",
        "/api/governance/audit/logs",
        "/api/governance/audit-logs",
        "/api/governance/control/preview",
        "/api/governance/control/apply",
        "/api/governance/feedback",
    }

    assert expected_paths.issubset(paths)
    assert "/api/governance/governance/overview" not in paths
