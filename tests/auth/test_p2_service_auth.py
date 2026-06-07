"""P2-1 and P2-3 inline tests — run from project root via pytest."""
import os
import pytest

os.environ.setdefault("INTERNAL_SERVICE_HMAC_SECRET", "testsecret")


def test_service_auth_hmac_valid():
    from auth.service_auth import sign_internal_request, verify_internal_request
    body = b'{"x": 1}'
    headers = sign_internal_request(body, "billing-worker")
    assert verify_internal_request(
        headers["X-Service-Id"],
        headers["X-Request-Timestamp"],
        headers["X-Request-Signature"],
        body,
    )


def test_service_auth_hmac_tampered():
    from auth.service_auth import sign_internal_request, verify_internal_request
    body = b'{"x": 1}'
    headers = sign_internal_request(body, "billing-worker")
    assert not verify_internal_request(
        headers["X-Service-Id"],
        headers["X-Request-Timestamp"],
        headers["X-Request-Signature"],
        b'{"tampered": 1}',
    )


def test_service_auth_missing_headers():
    from auth.service_auth import verify_internal_request
    assert not verify_internal_request("", "", "", b"body")


def test_org_policy_ip_allowlist():
    from auth.org_policies import _ip_is_allowed
    assert _ip_is_allowed("10.1.2.3", ["10.0.0.0/8"])
    assert not _ip_is_allowed("192.168.1.1", ["10.0.0.0/8"])
    assert _ip_is_allowed("1.2.3.4", [])   # empty allowlist = open


def test_org_policy_set_get():
    from auth.org_policies import OrgPolicy, AllowedAuthMethod, set_org_policy, get_org_policy
    p = OrgPolicy(org_id="acme-test", auth_method=AllowedAuthMethod.JWT_ONLY)
    set_org_policy(p)
    assert get_org_policy("acme-test").auth_method == AllowedAuthMethod.JWT_ONLY


def test_org_policy_default():
    from auth.org_policies import get_org_policy, AllowedAuthMethod
    default = get_org_policy("nonexistent-org-xyz")
    assert default.auth_method == AllowedAuthMethod.BOTH
