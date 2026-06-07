"""
scratch/test_fixes_phase15.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Automated SRE verification tests for Phase 15 secrets operations & governance.
Validates historical git auditing, bidirectional topology obfuscation,
rotation SLA audits, and developer endpoint posture gates.
"""
from __future__ import annotations

import pytest


# ── 1. Test Bidirectional Metadata & Topology Obfuscation ──
def test_topology_governance_obfuscation():
    from services.security.topology_governance import TopologyGovernance
    
    # Internal payload containing sensitive topology details
    internal_config = {
        "active_models": ["openai_gpt4o", "groq_llama3_70b", "other_unmapped_model"],
        "active_breakers": {
            "openai_gpt4o": "margin_circuit_breaker",
            "groq_llama3_8b": "economic_circuit_breaker",
        },
        "system_rules": "ssrf_trust_ips",
    }
    
    # Obfuscate payload
    public_config = TopologyGovernance.obfuscate(internal_config)
    
    # Assert sensitive topologies are cleanly masked
    assert "openai_gpt4o" not in public_config["active_models"]
    assert "tier_extreme" in public_config["active_models"]
    assert "service_edge_alpha" in public_config["active_models"]
    assert public_config["active_breakers"]["tier_extreme"] == "gateway_circuit_a"
    assert public_config["active_breakers"]["service_edge_beta"] == "gateway_circuit_b"
    assert public_config["system_rules"] == "network_trust_b"
    # Unmapped keys are untouched
    assert "other_unmapped_model" in public_config["active_models"]
    
    # Deobfuscate public config back to internal terms
    restored_config = TopologyGovernance.deobfuscate(public_config)
    assert restored_config == internal_config


# ── 2. Test SRE Secrets Rotation SLA Auditor ──
def test_secrets_rotation_sla_auditing():
    from services.security.rotation_auditor import SecretsRotationAuditor
    import time
    
    auditor = SecretsRotationAuditor()
    
    # A. Verify default audit detects the stale JWT key
    report = auditor.audit_rotation_sla()
    assert report["compliant"] is False
    assert report["breached_count"] == 1
    assert any(k["name"] == "jwt_signing_secret" for k in report["breached_keys"])
    
    # B. Update the stale credential to be freshly rotated
    auditor.register_credential("jwt_signing_secret", time.time() - (5 * 24 * 3600), "Rotated JWT key")
    
    # Verify compliant status restored
    new_report = auditor.audit_rotation_sla()
    assert new_report["compliant"] is True
    assert new_report["breached_count"] == 0
    assert new_report["healthy_count"] == 3


# ── 3. Test Zero-Downtime Rotation Simulation ──
def test_zero_downtime_rotation_simulation():
    from services.security.rotation_auditor import SecretsRotationAuditor
    
    auditor = SecretsRotationAuditor()
    steps = auditor.simulate_zero_downtime_rotation("postgres_db_role")
    
    # Assert all zero-downtime rotation phases are fully executed
    assert len(steps) == 6
    assert "[INIT]" in steps[0]
    assert "new key segment" in steps[2]
    assert "dynamic authentication" in steps[4]
    assert "Revoked old key" in steps[5]


# ── 4. Test Developer Posture Guard Shell History Scan ──
def test_dev_posture_shell_history_scanner():
    from scripts.verify_dev_posture import audit_shell_history
    
    # Mock history log containing a leaked OpenAI key and dynamic Vault key
    mock_leaked_history = (
        "cd projects\n"
        "export OPENAI_API_KEY=sk-abc123456789012345678901234567890123456789012345\n"
        "python main.py --env=prod --token=hvs.somevaulttokenhere12345\n"
        "ls -la\n"
    )
    
    alerts = audit_shell_history(mock_history=mock_leaked_history)
    
    # Verify shell history audit accurately raises alerts
    assert len(alerts) == 2
    assert any("Exposed secret" in a and "sk-abc" in a for a in alerts)
    assert any("Exposed secret" in a and "hvs.some" in a for a in alerts)
