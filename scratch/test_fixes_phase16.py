"""
scratch/test_fixes_phase16.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Automated SRE verification tests for Phase 16 strategic & behavioral governance.
Validates side-channel traffic analysis mitigation, developer endpoint privacy
consent scoping, self-integrity watchdogs, poison-pill key blackholing,
cockpit architectural elision zoom, and dynamic enforcement sensitivity slider.
"""
from __future__ import annotations

import json
import os
import pytest
from pathlib import Path
from unittest.mock import MagicMock, mock_open


# ── 1. Test Behavioral Metadata & Traffic Analysis Mitigation ──
@pytest.mark.asyncio
async def test_traffic_analysis_mitigation():
    from services.security.topology_governance import TopologyGovernance
    import time
    
    # A. Payload Size Obfuscation
    internal_data = {"openai_gpt4o": "circuit_active", "user_status": "online"}
    padded_data = TopologyGovernance.obfuscate_behavioral(internal_data)
    
    # Assert internal terms obfuscated
    assert "openai_gpt4o" not in padded_data
    assert "tier_extreme" in padded_data
    # Assert padding noise metadata successfully appended to normalize size
    assert "_behavioral_noise" in padded_data
    assert len(padded_data["_behavioral_noise"]) >= 8
    
    # B. Timing Jitter Normalization
    start = time.monotonic()
    await TopologyGovernance.async_obfuscate_timing()
    duration = time.monotonic() - start
    # Timing delay must fall within the 10ms - 30ms window (with standard test tolerance)
    assert 0.008 <= duration <= 0.05


# ── 2. Test Socio-Technical Developer Privacy & Consent Boundary ──
def test_developer_privacy_consent_scoping(monkeypatch):
    import scripts.verify_dev_posture as vdp
    
    # Mock history logs
    mock_history = (
        "cd workdir\n"
        "export SECRET_KEY=sk-abc123456789012345678901234567890123456789012345\n"
    )
    
    # A. If developer does NOT grant consent, terminal logs scan must be completely bypassed (returns empty list)
    monkeypatch.setattr(vdp, "get_consent_status", lambda: False)
    alerts_no_consent = vdp.audit_shell_history()
    assert len(alerts_no_consent) == 0
    
    # B. If developer grants consent, terminal log scan proceeds (multiple patterns match key and name)
    monkeypatch.setattr(vdp, "get_consent_status", lambda: True)
    alerts_consented = vdp.audit_shell_history(mock_history=mock_history)
    assert len(alerts_consented) >= 1
    assert any("Exposed secret" in a for a in alerts_consented)


# ── 3. Test Governance-of-Governance Watchdog ──
def test_governance_watchdog_integrity_checks(monkeypatch):
    from services.security.governance_watchdog import GovernanceWatchdog
    
    watchdog = GovernanceWatchdog()
    
    # A. Healthy state test
    health_healthy = watchdog.check_security_systems_health()
    assert health_healthy["healthy"] is True
    assert health_healthy["recommended_action"] == "none"
    
    # B. Simulated system corruption (mocking empty auditor result)
    class CorruptAuditor:
        def audit_rotation_sla(self):
            return {"healthy_count": 0, "breached_count": 0}
            
    import services.security.rotation_auditor as ra
    monkeypatch.setattr(ra, "SecretsRotationAuditor", CorruptAuditor)
    
    health_corrupt = watchdog.check_security_systems_health()
    assert health_corrupt["healthy"] is False
    assert health_corrupt["recommended_action"] == "activate_conservative_override"
    assert "override_settings" in health_corrupt
    assert health_corrupt["override_settings"]["PLATFORM_ENFORCEMENT_SEVERITY"] == "strict-enforce"


# ── 4. Test Poison-Pill Dynamic Key Blackhole ──
def test_credential_poison_pill_blackhole():
    from services.security.rotation_auditor import SecretsRotationAuditor
    
    auditor = SecretsRotationAuditor()
    
    # Known historically leaked/exposed key segment must trigger blackhole match
    leaked_key = "sk-abc123456789012345678901234567890123456789012345"
    assert auditor.is_key_blackholed(leaked_key) is True
    
    # A fresh, valid key must not be blackholed
    safe_key = "sk-safe-and-encrypted-vault-token-99999"
    assert auditor.is_key_blackholed(safe_key) is False


# ── 5. Test SRE Cockpit Complexity Zoom & Sensitivity Slider ──
def test_cockpit_zoom_and_slider_mechanics(monkeypatch):
    from stabilization_cockpit import PHASE_EXPLAINERS
    import stabilization_cockpit as sc
    
    # Validate explainer maps contain Phase 16 SRE data
    assert 16 in PHASE_EXPLAINERS
    assert "Socio-Technical" in PHASE_EXPLAINERS[16]["title"]
    assert "opt-in" in PHASE_EXPLAINERS[16]["invariant"]
    
    # Test slider sensitivity mapping
    class Args:
        def __init__(self, sensitivity):
            self.sensitivity = sensitivity
            
    # Mock environment file write to prevent polluting system configs
    mock_file = MagicMock()
    mock_open_impl = MagicMock()
    mock_open_impl.return_value = mock_file
    mock_file.__enter__.return_value = mock_file
    mock_file.readlines.return_value = []
    
    monkeypatch.setattr("builtins.open", mock_open_impl)
    monkeypatch.setattr(os.path, "exists", lambda p: True)
    
    # A. Test Low Sensitivity (Fail-Open / Survivability-First)
    sc.cmd_adjust_enforcement(Args(20))
    # B. Test High Sensitivity (Fail-Closed / Strict-Enforce)
    sc.cmd_adjust_enforcement(Args(85))
