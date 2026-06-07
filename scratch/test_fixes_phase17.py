"""
scratch/test_fixes_phase17.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Automated SRE verification tests for Phase 17 browser governance & observability.
Validates connect-src/report-uri CSP headers, Trusted Types policy sanitizations,
extension DOM tamper fingerprinting, CSP violation telemetry routing, and cockpit zoom.
"""
from __future__ import annotations

import json
import pytest
from httpx import AsyncClient, ASGITransport
from api import app


# ── 1. Test CSP Connect-Src and Report-Uri Header Injection ──
@pytest.mark.asyncio
async def test_csp_streaming_egress_and_reporting_headers():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        response = await ac.get("/ready")
        
        assert "Content-Security-Policy" in response.headers
        csp = response.headers["Content-Security-Policy"]
        
        # Verify connect-src restricts background event streaming and socket ports
        assert "connect-src 'self'" in csp
        assert "ws://localhost:*" in csp
        
        # Verify report-uri is active and points to telemetry reporting router
        assert "report-uri /api/security/csp-report" in csp


# ── 2. Test Trusted Types Dynamic Policy Manager ──
def test_trusted_types_sanitization():
    from services.security.trusted_types_governance import TrustedTypesGovernance
    
    tt = TrustedTypesGovernance()
    
    # Assert standard policies are registered
    assert "default" in tt.list_policies()
    assert "dompurify" in tt.list_policies()
    
    # A. Secure Default HTML policy: strip event handlers and script tags
    dirty_html = "<p>Hello</p><script>alert(1)</script><div onclick='exploit()'>Exploit</div>"
    clean_html = tt.create_trusted_html("default", dirty_html)
    
    # Verify strict escaping/stripping
    assert "<script>" not in clean_html
    assert "onclick" not in clean_html
    assert "<p>Hello</p>" in clean_html


# ── 3. Test CSP Telemetry Violation Reporting API ──
@pytest.mark.asyncio
async def test_csp_telemetry_violation_router():
    from routers.csp_report_router import get_csp_violations_stats
    
    # Baseline stats
    stats = get_csp_violations_stats()
    prior_count = stats["total_violations"]
    
    # Browser violation report payload
    payload = {
        "csp-report": {
            "document-uri": "http://test/docs",
            "blocked-uri": "http://evil.com/malicious.js",
            "violated-directive": "script-src 'self'",
            "original-policy": "default-src 'self'; report-uri /api/security/csp-report",
            "source-file": "index.js",
            "line-number": 42
        }
    }
    
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        response = await ac.post("/api/security/csp-report", json=payload)
        
        # SRE endpoint returns 204 No Content
        assert response.status_code == 204
        
        # Assert violation successfully registered and incremented
        new_stats = get_csp_violations_stats()
        assert new_stats["total_violations"] == prior_count + 1
        assert new_stats["last_violation"]["blocked_uri"] == "http://evil.com/malicious.js"


# ── 4. Test Telemetry DOM Tampering & Malicious Extensions Detection ──
def test_extension_dom_tamper_detection():
    from services.security.extension_tamper_detector import ExtensionTamperDetector
    
    detector = ExtensionTamperDetector(active_nonce="secure_nonce_123")
    
    # Mock DOM script nodes
    mock_dom = [
        # Injected script from browser extension package
        {"type": "script", "src": "chrome-extension://evil-ext-id/hook.js", "nonce": ""},
        # Un-nonced dynamic inline script tag
        {"type": "script", "src": "", "nonce": "bad_nonce", "content": "console.log('hijacked')"},
        # A valid script tag matching the active secure nonce
        {"type": "script", "src": "", "nonce": "secure_nonce_123", "content": "console.log('safe')"}
    ]
    
    analysis = detector.detect_dom_tampering(mock_dom)
    
    # Assert DOM mutations successfully fingerprinted
    assert analysis["tampered"] is True
    assert analysis["anomalies_count"] == 3
    
    types = [a["type"] for a in analysis["anomalies"]]
    assert "extension_resource_load" in types
    assert "unnonced_script_injection" in types


# ── 5. Test SRE Cockpit Upgrades for Phase 17 ──
def test_cockpit_phase_17_diagnostics():
    from stabilization_cockpit import PHASE_EXPLAINERS
    
    # Assert Phase 17 explainers exist in Cockpit
    assert 17 in PHASE_EXPLAINERS
    assert "Security Observability" in PHASE_EXPLAINERS[17]["title"]
    assert "connect-src" in PHASE_EXPLAINERS[17]["debug"]


# ── 6. Test Advanced CSP Telemetry Size Caps & Rate Limits & Deduplication ──
@pytest.mark.asyncio
async def test_csp_telemetry_hardening_governance():
    from routers.csp_report_router import get_csp_violations_stats
    
    # A. Size limits check: send oversize body
    payload_oversize = {
        "csp-report": {
            "document-uri": "http://test/docs",
            "blocked-uri": "http://evil.com/" + "A" * 9000,  # Oversize!
            "violated-directive": "script-src 'self'",
            "original-policy": "default-src 'self'",
        }
    }
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        response = await ac.post("/api/security/csp-report", json=payload_oversize)
        assert response.status_code == 400

    # B. Duplicate suppression check
    stats_before = get_csp_violations_stats()
    prior_dups = stats_before["duplicated_suppressed"]
    prior_violations = stats_before["total_violations"]

    payload_dup = {
        "csp-report": {
            "document-uri": "http://test/docs",
            "blocked-uri": "http://evil-spam.com/script.js",
            "violated-directive": "script-src 'self'",
            "original-policy": "default-src 'self'",
        }
    }
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # First call registers
        response1 = await ac.post("/api/security/csp-report", json=payload_dup)
        assert response1.status_code == 204
        
        # Second call is suppressed as a duplicate
        response2 = await ac.post("/api/security/csp-report", json=payload_dup)
        assert response2.status_code == 204

    stats_after = get_csp_violations_stats()
    assert stats_after["duplicated_suppressed"] == prior_dups + 1
    assert stats_after["total_violations"] == prior_violations + 1


# ── 7. Test Shadow DOM & Native Hook tampertasting ──
def test_shadow_dom_and_api_hook_fingerprinting():
    from services.security.extension_tamper_detector import ExtensionTamperDetector
    
    detector = ExtensionTamperDetector(active_nonce="secure_nonce_123")
    
    # Mock nested nodes representing Shadow DOM containing an un-nonced script element
    mock_dom = [{
        "type": "div",
        "id": "shadow-host",
        "shadow_root": [
            {"type": "script", "src": "", "nonce": "bad_nonce", "content": "console.log('shadow-injection')"}
        ]
    }]
    
    # Mock window object indicating hijacked fetch
    window_objects = {
        "fetch": {"is_hijacked": True, "monkey_patched": True}
    }
    
    analysis = detector.detect_dom_tampering(mock_dom, window_objects=window_objects)
    
    assert analysis["tampered"] is True
    types = [a["type"] for a in analysis["anomalies"]]
    assert "unnonced_script_injection" in types
    assert "api_hook_tampering" in types


# ── 8. Test Trusted Types Dynamic Registry & Audit Mode ──
def test_trusted_types_exception_registry_and_audit_mode():
    from services.security.trusted_types_governance import TrustedTypesGovernance
    
    # Initialize in audit mode
    tt = TrustedTypesGovernance(audit_mode=True)
    
    # Dynamically register custom third-party SDK policy exception
    custom_policy = {
        "allow_html": True,
        "allow_script": False,
        "sanitizer_rules": ["strip_event_handlers"]
    }
    tt.register_policy("google-tag-manager", custom_policy)
    
    # Assert listed
    assert "google-tag-manager" in tt.list_policies()
    
    # Validate registered policy works
    dirty_html = "<div>GTM HTML</div><script>alert(1)</script>"
    clean_html = tt.create_trusted_html("google-tag-manager", dirty_html)
    assert "GTM HTML" in clean_html
    
    # Unregistered policy in audit mode should NOT raise value error, but fallback safely
    clean_fallback = tt.create_trusted_html("unregistered-legacy-sdk", dirty_html)
    assert "<script>" not in clean_fallback

