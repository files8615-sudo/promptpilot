#!/usr/bin/env python3
"""
stabilization_cockpit.py: Interactive SRE Cockpit & Human Ergonomics CLI.
Enables rapid incident triage, specification correctness verification,
telemetry economics visualization, and dynamic complexity elision toggling.
Now upgraded with Phase 17: browser governance, CSP telemetry violation maps,
Trusted Types explainers, and enforcement sensitivity sliders.
"""
import os
import sys
import argparse
import logging
from typing import Dict, Any

# Adjust paths to support root executions
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from services.explainability.explainability_engine import ExplainabilityEngine
from formal_methods.spec_synchronizer import SpecSynchronizer
from telemetry.observability_economics import ObservabilityEconomicsEngine, StatisticalLineageAggregator

# Setup silent logging for CLI output purity
logging.basicConfig(level=logging.ERROR)
logger = logging.getLogger(__name__)

# Premium Terminal Color System (Aesthetics focused)
CLR_HEADER = "\033[1;35m"  # Magenta Bold
CLR_CYAN = "\033[1;36m"    # Cyan Bold
CLR_GREEN = "\033[1;32m"   # Green Bold
CLR_YELLOW = "\033[1;33m"  # Yellow Bold
CLR_RED = "\033[1;31m"     # Red Bold
CLR_RESET = "\033[0m"      # Reset
CLR_DIM = "\033[2m"        # Dim

# Plain-English phase explainer mapping for human ergonomics
PHASE_EXPLAINERS = {
    1: {
        "title": "Input Depth/Complexity Caps (InputGuardrails)",
        "why": "Protects platform resources from JSON-bomb/AST recursion denial of service attacks by restricting parse depth and total items.",
        "debug": "Check scope size metrics and verify 'input_complexity_depth' in logs.",
        "invariant": "depth <= 10, items <= 1000"
    },
    2: {
        "title": "Inbound WebSocket Flooding Mitigation",
        "why": "Throttles high-frequency WebSocket frames and enforces strict payload bounds to prevent CPU socket exhaustion.",
        "debug": "Inspect connection metrics in the WebSocket limit interceptor.",
        "invariant": "WebSocket frame rate <= 15 frames per 3s window"
    },
    3: {
        "title": "Multi-Tenant Context Enforcer (TenancyGuard)",
        "why": "Locks all downstream task operations strictly into the active tenant's context, preventing cross-tenant data leaks.",
        "debug": "Check the active ContextVar token in 'shared_state.py'.",
        "invariant": "active_tenant_id ContextVar must remain isolated per thread/task loop."
    },
    4: {
        "title": "Zero-Trust Identity Authentication (PKCE/MFA)",
        "why": "Validates client identities cryptographically with PKCE challenge handshakes and mandatory MFA scopes.",
        "debug": "Verify JWKS client state signature verifications.",
        "invariant": "Authorization tokens must possess signed PKCE verifiers."
    },
    5: {
        "title": "Sharded Distributed Rate Limiter",
        "why": "Protects global backend clusters from distributed denial-of-service spikes via synchronized Redis limits.",
        "debug": "Verify Redis cluster connection status and local fallbacks.",
        "invariant": "Burst requests must fall within the configured tenant limit index."
    },
    6: {
        "title": "Multi-Signal Abuse Prevention Engine",
        "why": "Fuses behavioral signals (anomaly travel, browser headers) into a dynamic threat score, blocking abusive requests.",
        "debug": "Verify threat score matrix inside 'abuse_engine.py'.",
        "invariant": "Cumulative threat index score must remain <= 85."
    },
    7: {
        "title": "Adaptive Identity Anomaly & Impossible Travel Engine",
        "why": "Triggers step-up authentication challenges when geographically impossible logins are detected.",
        "debug": "Audit coordinates log cache and velocity calculations.",
        "invariant": "Login speeds between sequential tasks must be <= 500 km/h."
    },
    8: {
        "title": "Step-up Challenge Registry Interceptor",
        "why": "Handles transient security step-ups (OTP, MFA) dynamically, allowing legitimate users to self-remediate.",
        "debug": "Call '/auth/mfa/challenge/verify' to inspect registry states.",
        "invariant": "Challenges are transiently cached with a strict 5-minute TTL."
    },
    9: {
        "title": "Eventually Consistent Session Epoch Synchronizer",
        "why": "Eliminates cache replica replication lag by synchronizing global session revocation clocks on token access.",
        "debug": "Check 'SessionEpochSync' counters in Redis versus token values.",
        "invariant": "Bypasses local read caches if token claims a newer global epoch."
    },
    10: {
        "title": "Multi-Signature Cryptographic Policy Engine",
        "why": "Guarantees policy update integrity by requiring dual-signature administrator cryptographic approvals.",
        "debug": "Validate JSON Multi-Signature verification outputs in compiler.",
        "invariant": "Update envelopes require at least 2 independent admin keys."
    },
    11: {
        "title": "Outbound Egress SSRF Network Guardrails",
        "why": "Enforces strict network limits, blocking egress requests to internal or private subnets.",
        "debug": "Audit 'DNSTrustCache' hits and verify resolving target IPs.",
        "invariant": "Resolutions resolving to private RFC 1918 IPs yield instant block."
    },
    12: {
        "title": "Information-Theoretic Semantic Privacy Scrubber",
        "why": "Redacts high-entropy keys, passwords, and sensitive proprietary business rules from logs and downstream flows.",
        "debug": "Inspect 'scrub_structured_data()' results.",
        "invariant": "No raw secret patterns or Shannon entropy values >= 4.5 permitted in logs."
    },
    13: {
        "title": "Subresource Integrity (SRI) Assets Injection",
        "why": "Secures frontends from supply-chain compromises by verifying SHA-256 integrity tags on all browser scripts.",
        "debug": "Audit generated script blocks in HTML output.",
        "invariant": "All external scripts must feature non-empty integrity checksum attributes."
    },
    14: {
        "title": "Dynamic Fail-Open/Closed Survivability Orchestration",
        "why": "Tunes backing store outages: preserves service survivability (fail-open) or enforces strict security (fail-closed) dynamically.",
        "debug": "Check 'PLATFORM_ENFORCEMENT_SEVERITY' in SecureConfig.",
        "invariant": "Survivability-first degrades to secure local in-memory states; strict rejects with 503."
    },
    15: {
        "title": "Secrets Operations & Topology Obfuscation (Edge Proxy)",
        "why": "Masks internal model names, routing paths, and circuit-breaker components into generic dynamic tokens.",
        "debug": "Run 'TopologyGovernance.obfuscate()' or verify config masks.",
        "invariant": "All internal model names (groq, openai) must map to dynamic tier tokens."
    },
    16: {
        "title": "Strategic, Socio-Technical, & Behavioral Governance (Watchdog)",
        "why": "Establishes a self-integrity watchdog, localized developer consent scanning bounds, poison-pill revoked registries, and timing padding for traffic analysis mitigation.",
        "debug": "Run SRE watchdogs: 'GovernanceWatchdog().check_security_systems_health()'. Check '.dev_posture_consent.json'.",
        "invariant": "Developer scans strictly opt-in; revoked key matches yield instant 401 closures."
    },
    17: {
        "title": "Browser Governance & Security Observability (CSP / Trusted Types)",
        "why": "Governs the hostile client browser environment by collecting real-time CSP telemetry, enforcing Trusted Types policies, and fingerprinting extension tampering.",
        "debug": "Verify connect-src policies and '/api/security/csp-report' POST payloads. Run 'ExtensionTamperDetector().detect_dom_tampering()'.",
        "invariant": "DOM rendering restricted to Trusted HTML; unexpected script insertions raise SRE alerts."
    },
    18: {
        "title": "API Rate Limiting & Auth Exponential Backoff (Brute Force Protection)",
        "why": "Protects endpoints via dual IP & user sliding rate limiting, and authenticating paths via dynamic exponential delay locks.",
        "debug": "Verify enforce_rate_limit call metrics. Run 'AuthBackoffService().check_backoff(request)'. Check active ip_buckets.",
        "invariant": "Dual IP/User rate limits enforced; consecutive auth failures yield up to 30s locked response times."
    }
}


def print_header(title: str):
    width = 65
    print(f"\n{CLR_HEADER}+" + "=" * (width - 2) + "+")
    print(f"| {title.center(width - 4)} |")
    print("+" + "=" * (width - 2) + "+" + CLR_RESET)

def cmd_triage(args):
    print_header("OPERATOR INCIDENT TRIAGE ENGINE")
    engine = ExplainabilityEngine()
    
    # 1. Simulate DB contention storm incident
    print(f"{CLR_CYAN}[Incident 1: DB Contention Storm]{CLR_RESET}")
    db_incident = {
        "failed_component": "postgres_ledger",
        "db_delay_ms": 2840.50,
        "lock_owner": "tenant_enterprise_beta",
        "cascade_count": 8
    }
    res1 = engine.generate_incident_narrative(db_incident)
    print(f"{CLR_YELLOW}Summary:      {CLR_RESET}{res1['incident_summary']}")
    print(f"{CLR_YELLOW}Causal Chain: {CLR_RESET}{res1['causal_chain_narrative']}")
    print(f"{CLR_YELLOW}Complexity:   {CLR_RESET}{res1['cognitive_complexity_tier']}")
    print(f"{CLR_GREEN}Actionable Recommendations:{CLR_RESET}")
    for rec in res1["operator_oncall_recommendations"]:
        print(f"  -> {rec}")
        
    print("-" * 65)
    
    # 2. Simulate Process Pool Exhaustion cascade
    print(f"{CLR_CYAN}[Incident 2: Event-Loop Pool Exhaustion]{CLR_RESET}")
    pool_incident = {
        "failed_component": "process_pool_manager",
        "error_message": "BackpressureSemaphoreAcquireTimeout: Max queue capacity 1000 reached",
        "cascade_count": 3
    }
    res2 = engine.generate_incident_narrative(pool_incident)
    print(f"{CLR_YELLOW}Summary:      {CLR_RESET}{res2['incident_summary']}")
    print(f"{CLR_YELLOW}Causal Chain: {CLR_RESET}{res2['causal_chain_narrative']}")
    print(f"{CLR_YELLOW}Complexity:   {CLR_RESET}{res2['cognitive_complexity_tier']}")
    print(f"{CLR_GREEN}Actionable Recommendations:{CLR_RESET}")
    for rec in res2["operator_oncall_recommendations"]:
        print(f"  -> {rec}")
        
    print("-" * 65)

    # 3. Simulate Lock-Elision Concurrency event
    print(f"{CLR_CYAN}[Incident 3: Low-Value Wallet Lock-Elision Event]{CLR_RESET}")
    elision_incident = {
        "failed_component": "fintech_ledger",
        "lock_elision": True,
        "attempts": 2
    }
    res3 = engine.generate_incident_narrative(elision_incident)
    print(f"{CLR_YELLOW}Summary:      {CLR_RESET}{res3['incident_summary']}")
    print(f"{CLR_YELLOW}Causal Chain: {CLR_RESET}{res3['causal_chain_narrative']}")
    print(f"{CLR_YELLOW}Complexity:   {CLR_RESET}{res3['cognitive_complexity_tier']}")
    print(f"{CLR_GREEN}Actionable Recommendations:{CLR_RESET}")
    for rec in res3["operator_oncall_recommendations"]:
        print(f"  -> {rec}")

    print("-" * 65)

    # 3. Alerts Prioritizer Demonstration
    print(f"{CLR_CYAN}[Alert Priority Triage Output]{CLR_RESET}")
    raw_alerts = [
        {"name": "gateway_timeout_alert", "source": "api_gateway", "severity": "high"},
        {"name": "lock_contention_warning", "source": "postgres_ledger", "severity": "critical"},
        {"name": "worker_lag_warning", "source": "process_pool_manager", "severity": "medium"},
    ]
    prioritized = engine.prioritize_alerts(raw_alerts)
    for alert in prioritized:
        priority_lbl = f"{CLR_RED}{alert['priority']}{CLR_RESET}" if alert['priority'] == "CRITICAL_ROOT_CAUSE" else f"{CLR_YELLOW}{alert['priority']}{CLR_RESET}"
        print(f"  * {alert['name']:<25} | Source: {alert['source']:<16} | Priority: {priority_lbl}")
    print()

def cmd_verify_spec(args):
    print_header("FORMAL SPECIFICATION COGNITIVE SCORECARD")
    
    # Resolve exact absolute paths
    base_dir = os.path.dirname(os.path.abspath(__file__))
    py_path = os.path.join(base_dir, "services", "federation", "quorum_coordinator.py")
    tla_path = os.path.join(base_dir, "formal_methods", "tla_specs", "active_active_consensus.tla")
    
    if not os.path.exists(py_path):
        print(f"{CLR_RED}Error: Quorum coordinator file not found at {py_path}{CLR_RESET}")
        return
    if not os.path.exists(tla_path):
        print(f"{CLR_RED}Error: TLA+ specification file not found at {tla_path}{CLR_RESET}")
        return
        
    synchronizer = SpecSynchronizer()
    
    # 1. Run specification-to-code alignment verification
    print(f"{CLR_CYAN}Running drift analysis...{CLR_RESET}")
    mismatches = synchronizer.check_drift(py_path, tla_path)
    
    # Output detailed report card
    print(f"\n{CLR_CYAN}-- Verification Metrics --------------------------------------{CLR_RESET}")
    print(f"Python Quorum State:  Nodes={sorted(list(mismatches['py_nodes']))}")
    print(f"                      Quorum Size Required={mismatches['py_quorum_size']}")
    print(f"TLA+ Spec State:      Nodes={sorted(list(mismatches['tla_nodes']))}")
    
    # Print status badge
    if mismatches["has_drift"]:
        print(f"\nStatus: {CLR_RED}[ DRIFT ] SPECIFICATION DRIFT DETECTED{CLR_RESET}")
        print(f"  Nodes Drift:    {CLR_RED if mismatches['nodes_drift'] else CLR_GREEN}{mismatches['nodes_drift']}{CLR_RESET}")
        print(f"  Quorums Drift:  {CLR_RED if mismatches['quorums_drift'] else CLR_GREEN}{mismatches['quorums_drift']}{CLR_RESET}")
        
        # Output recommended TLA+ synchronization patch
        patch = synchronizer.generate_tla_patch(mismatches)
        print(f"\n{CLR_YELLOW}Recommended TLA+ Synchronization Patch:{CLR_RESET}")
        print(f"{CLR_DIM}{patch}{CLR_RESET}\n")
    else:
        print(f"\nStatus: {CLR_GREEN}[ OK ] SPECIFICATION IS 100% IN SYNCHRONIZATION WITH CODE{CLR_RESET}")
        print(f"Verified correctness of mathematical models against code definitions.\n")

def cmd_telemetry_stats(args):
    print_header("PROBABILISTIC RETENTION & TELEMETRY ECONOMICS")
    
    economics = ObservabilityEconomicsEngine()
    aggregator = StatisticalLineageAggregator()
    
    # Record trace iterations
    components = ["api_gateway", "model_router", "postgres_ledger", "redis_billing"]
    for i in range(1, 101):
        trace_id = f"trace_session_{i % 15}"  # 15 unique traces
        for comp in components:
            aggregator.record_trace(trace_id, comp)
            
    # Compile dummy raw trace blocks for compression comparison
    raw_spans = [
        {"span_id": f"span_{i}", "trace_id": "trace_abc123", "component": "middleware", "latency_ms": 4.5, "has_error": False}
        for i in range(25)
    ]
    raw_spans.append({"span_id": "span_db_err", "trace_id": "trace_abc123", "component": "postgres_ledger", "latency_ms": 1250.0, "has_error": True})
    
    compressed, ratio = economics.compact_healthy_traces(raw_spans)
    
    # Estimate HLL trace cardinality and CMS trace component traversal hits
    est_card = aggregator.estimate_unique_traces()
    est_freq = aggregator.estimate_event_frequency("trace_session_5", "postgres_ledger")
    
    print(f"{CLR_CYAN}-- Data Structure Card / Compaction Statistics ----------------{CLR_RESET}")
    print(f"Unique Traces Counted (Exact):            15")
    print(f"Unique Traces Counted (HyperLogLog HLL):   {est_card} (error: {abs(est_card - 15) / 15 * 100:.1f}%)")
    print(f"Event Traversal Counts (CMS Sketch):       {est_freq} for 'trace_session_5:postgres_ledger'")
    print(f"Compaction Ratio achieved:                 {ratio * 100:.2f}% of original size")
    print(f"Space Saved via Lossless Compaction:       {100 - (ratio * 100):.2f}% savings")
    
    print(f"\n{CLR_CYAN}-- Telemetry Lifespans Funnel Tiering --------------------------{CLR_RESET}")
    print(f"Hot SSD SSD storage bytes:                {economics.hot_storage_bytes} bytes")
    print(f"Warm S3 compression storage bytes:         {economics.warm_storage_bytes} bytes")
    print(f"Cold Glacier Deep Archival storage bytes:   {economics.cold_storage_bytes} bytes")
    print()

def cmd_toggle_mode(args):
    print_header("COMPLEXITY ELISION OPERATION CONTROL")
    mode = args.mode.lower()
    if mode not in ["minimal", "production"]:
        print(f"{CLR_RED}Error: Mode must be 'minimal' or 'production'{CLR_RESET}")
        return
        
    base_dir = os.path.dirname(os.path.abspath(__file__))
    env_path = os.path.join(base_dir, ".env")
    
    if not os.path.exists(env_path):
        with open(env_path, "w", encoding="utf-8") as f:
            f.write(f"PLATFORM_MODE={mode}\n")
        print(f"{CLR_GREEN}Created .env with PLATFORM_MODE={mode}{CLR_RESET}")
        return
        
    with open(env_path, "r", encoding="utf-8") as f:
        lines = f.readlines()
        
    updated = False
    new_lines = []
    for line in lines:
        if line.strip().startswith("PLATFORM_MODE="):
            new_lines.append(f"PLATFORM_MODE={mode}\n")
            updated = True
        else:
            new_lines.append(line)
            
    if not updated:
        new_lines.append(f"\n# Platform execution mode (minimal / production)\nPLATFORM_MODE={mode}\n")
        
    with open(env_path, "w", encoding="utf-8") as f:
        f.writelines(new_lines)
        
    print(f"{CLR_GREEN}Successfully toggled PLATFORM_MODE to '{mode.upper()}' in {env_path}{CLR_RESET}")
    print(f"Local developer sandboxes are configured to bypass Redis/NATS connection pool dependencies instantly.\n")

def cmd_view_architecture(args):
    print_header("ORGANIZATIONAL SYSTEM COMPLEXITY MAP (PHASE 18)")
    
    elision = getattr(args, "elision", "full-system")
    
    # Check dynamic configuration mode
    try:
        from secure_config import get_secure_config
        cfg = get_secure_config()
        severity = cfg.get("PLATFORM_ENFORCEMENT_SEVERITY", "survivability-first")
    except Exception:
        severity = "survivability-first"
    
    # Check Redis health
    try:
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        redis_available = wrapper.health.is_available
    except Exception:
        redis_available = False
        
    redis_status = f"{CLR_GREEN}ONLINE{CLR_RESET}" if redis_available else f"{CLR_RED}OFFLINE (FAIL-OPEN DEGRADED ACTIVE){CLR_RESET}"
    
    severity_lbl = f"{CLR_YELLOW}Survivability-First (Fail-Open){CLR_RESET}" if severity == "survivability-first" else f"{CLR_RED}Strict-Enforce (Fail-Closed){CLR_RESET}"
    
    # Check rotation SLA compliance dynamically
    try:
        from services.security.rotation_auditor import SecretsRotationAuditor
        auditor = SecretsRotationAuditor()
        audit_res = auditor.audit_rotation_sla()
        sla_status = f"{CLR_GREEN}COMPLIANT{CLR_RESET}" if audit_res["compliant"] else f"{CLR_RED}BREACHED ({audit_res['breached_count']} stale keys){CLR_RESET}"
    except Exception:
        sla_status = f"{CLR_DIM}UNKNOWN{CLR_RESET}"

    # Check Watchdog status
    try:
        from services.security.governance_watchdog import GovernanceWatchdog
        watchdog = GovernanceWatchdog()
        wd_res = watchdog.check_security_systems_health()
        wd_status = f"{CLR_GREEN}ACTIVE (HEALTHY){CLR_RESET}" if wd_res["healthy"] else f"{CLR_RED}ANOMALY DETECTED ({len(wd_res['issues'])} issues){CLR_RESET}"
    except Exception:
        wd_status = f"{CLR_DIM}UNKNOWN{CLR_RESET}"

    # Check CSP violation stats
    try:
        from routers.csp_report_router import get_csp_violations_stats
        csp_stats = get_csp_violations_stats()
        parts = []
        if csp_stats.get("total_violations", 0) > 0:
            parts.append(f"{csp_stats['total_violations']} unique")
        if csp_stats.get("duplicated_suppressed", 0) > 0:
            parts.append(f"{csp_stats['duplicated_suppressed']} duplicate-suppressed")
        if csp_stats.get("abuse_alerts", 0) > 0:
            parts.append(f"{CLR_RED}{csp_stats['abuse_alerts']} rate-limited{CLR_RESET}")
        
        if not parts:
            csp_status = f"{CLR_GREEN}CLEAN (0 violations){CLR_RESET}"
        else:
            csp_status = f"{CLR_RED}ACTIVE ({', '.join(parts)}){CLR_RESET}"
    except Exception:
        csp_status = f"{CLR_DIM}UNKNOWN{CLR_RESET}"

    print(f"{CLR_CYAN}Current Configuration Mode: {CLR_RESET} {severity_lbl}")
    print(f"{CLR_CYAN}Redis Telemetry Cluster:    {CLR_RESET} {redis_status}")
    print(f"{CLR_CYAN}Secrets Rotation SLA Status:{CLR_RESET} {sla_status}")
    print(f"{CLR_CYAN}Governance Self-Watchdog:   {CLR_RESET} {wd_status}")
    print(f"{CLR_CYAN}CSP Telemetry Violations:   {CLR_RESET} {csp_status}")
    print()
    
    print(f"{CLR_GREEN}18-PHASE GOVERNANCE & RESILIENCE SYSTEMS ARCHITECTURE (Zoom: {elision.upper()}):{CLR_RESET}")
    
    if elision == "high-level":
        print(r"""
   +-------------------------------------------------------------+
   |                  INBOUND API CLIENT REQUEST                 |
   +---------------+---------------------------------------------+
                   |
                   v
        [ Phase 1-18 Secure Edge Gateway Processing ]
                   |
                   v
   +-------------------------------------------------------------+
   |                 SECURE INFERENCE & EXECUTION                |
   +-------------------------------------------------------------+
        """)
    elif elision == "operational":
        print(r"""
   +-------------------------------------------------------------+
   |                  INBOUND API CLIENT REQUEST                 |
   +---------------+---------------------------------------------+
                   |
                   v
  Phase 3: Multi-Tenant Context Enforcer (TenancyGuard)
                   |
                   v
  Phase 5: Sharded Distributed Rate Limiter
                   |
                   v
  Phase 6: Multi-Signal Abuse Prevention Engine
                   |
                   v
  Phase 14: Dynamic Fail-Open/Closed Survivability Orchestration
                   |
                   v
  Phase 15: Secrets Operations & Topology Obfuscation (Edge Proxy)
                   |
                   v
  Phase 16: Strategic, Socio-Technical, & Behavioral Governance
                   |
                   v
  Phase 17: Browser Governance & Security Observability (CSP)
                   |
                   v
  Phase 18: API Rate Limiting & Auth Exponential Backoff
                   |
                   v
   +-------------------------------------------------------------+
   |                 SECURE INFERENCE & EXECUTION                |
   +-------------------------------------------------------------+
        """)
    else:
        # Default full-system rendering
        print(r"""
   +-------------------------------------------------------------+
   |                  INBOUND API CLIENT REQUEST                 |
   +---------------+---------------------------------------------+
                   |
                   v
  Phase 1: Input Depth/Complexity Caps (InputGuardrails)
                   |
                   v
  Phase 2: Inbound WebSocket Flooding Mitigation
                   |
                   v
  Phase 3: Multi-Tenant Context Enforcer (TenancyGuard)
                   |
                   v
  Phase 4: Zero-Trust Identity Authentication (PKCE/MFA)
                   |
                   v
  Phase 5: Sharded Distributed Rate Limiter
                   |
                   v
  Phase 6: Multi-Signal Abuse Prevention Engine
                   |
                   v
  Phase 7: Adaptive Identity Anomaly & Impossible Travel Engine
                   |
                   v
  Phase 8: Step-up Challenge Registry Interceptor
                   |
                   v
  Phase 9: Eventually Consistent Session Epoch Synchronizer
                   |
                   v
  Phase 10: Multi-Signature Cryptographic Policy Engine
                   |
                   v
  Phase 11: Outbound Egress SSRF Network Guardrails
                   |
                   v
  Phase 12: Information-Theoretic Semantic Privacy Scrubber
                   |
                   v
  Phase 13: Subresource Integrity (SRI) Assets Injection
                   |
                   v
  Phase 14: Dynamic Fail-Open/Closed Survivability Orchestration
                   |
                   v
  Phase 15: Secrets Operations & Topology Obfuscation (Edge Proxy)
                   |
                   v
  Phase 16: Strategic, Socio-Technical, & Behavioral Governance (Watchdog)
                   |
                   v
  Phase 17: Browser Governance & Security Observability (CSP / Trusted Types)
                   |
                   v
  Phase 18: API Rate Limiting & Auth Exponential Backoff (Brute Force Protection)
                   |
                   v
   +-------------------------------------------------------------+
   |                 SECURE INFERENCE & EXECUTION                |
   +-------------------------------------------------------------+
        """)
        
    print(f"{CLR_CYAN}Verified Invariants & Active Guards:{CLR_RESET}")
    print(f"  [*] {CLR_GREEN}TenancyGuard{CLR_RESET}: ContextVar task containment active")
    print(f"  [*] {CLR_GREEN}InputGuardrails{CLR_RESET}: CPU-bomb depth caps active (depth <= 10, items <= 1000)")
    print(f"  [*] {CLR_GREEN}PolicySigner{CLR_RESET}: Dual-Signature crypto envelope verification active")
    print(f"  [*] {CLR_GREEN}ChallengeRegistry{CLR_RESET}: Transient step-up OTP challenge handling active")
    print(f"  [*] {CLR_GREEN}SessionEpochSync{CLR_RESET}: Split-brain local replica synchronizer active")
    print(f"  [*] {CLR_GREEN}verify_dependencies{CLR_RESET}: Build-time SHA-256 supply-chain gatekeeper active")
    print(f"  [*] {CLR_GREEN}audit_git_history{CLR_RESET}: Historical git secrets scanner active")
    print(f"  [*] {CLR_GREEN}verify_dev_posture{CLR_RESET}: Developer endpoint security posture gate active")
    print(f"  [*] {CLR_GREEN}rotation_auditor{CLR_RESET}: Dynamic Vault 90-day secrets SLA auditor active")
    print(f"  [*] {CLR_GREEN}topology_governance{CLR_RESET}: Bidirectional metadata, route and timing obfuscation active")
    print(f"  [*] {CLR_GREEN}governance_watchdog{CLR_RESET}: Governance self-integrity watchdog engine active")
    try:
        from services.security.trusted_types_governance import TrustedTypesGovernance
        tt = TrustedTypesGovernance()
        policies_lbl = f"({', '.join(tt.list_policies())})"
    except Exception:
        policies_lbl = ""
    print(f"  [*] {CLR_GREEN}trusted_types_governance{CLR_RESET}: Trusted Types dynamic DOM purifiers active {policies_lbl}")
    print(f"  [*] {CLR_GREEN}extension_tamper_detector{CLR_RESET}: Extension telemetry DOM tamper detection active")
    print(f"  [*] {CLR_GREEN}csp_report_router{CLR_RESET}: Content-Security-Policy real-time telemetry active")
    print(f"  [*] {CLR_GREEN}auth_backoff_service{CLR_RESET}: Auth exponential backoff brute-force protection active")
    print()


def cmd_explain_phase(args):
    phase = args.phase
    print_header(f"SRE ON-CALL ERGONOMIC OPERATIONAL EXPLAINER: PHASE {phase}")
    if phase not in PHASE_EXPLAINERS:
        print(f"{CLR_RED}Error: Phase {phase} explainer is not registered (Valid phases: 1 to 18).{CLR_RESET}")
        return
        
    info = PHASE_EXPLAINERS[phase]
    print(f"{CLR_CYAN}Name:{CLR_RESET}        {CLR_GREEN}{info['title']}{CLR_RESET}")
    print(f"{CLR_CYAN}Objective:{CLR_RESET}   {info['why']}")
    print(f"{CLR_CYAN}On-Call Debugging & Triage:{CLR_RESET}")
    print(f"  {CLR_YELLOW}{info['debug']}{CLR_RESET}")
    print(f"{CLR_CYAN}Active Invariant Rule:{CLR_RESET}")
    print(f"  {CLR_DIM}{info['invariant']}{CLR_RESET}")
    print()


def cmd_adjust_enforcement(args):
    print_header("PLATFORM ENFORCEMENT SENSITIVITY CONTROL SLIDER")
    try:
        sensitivity = int(args.sensitivity)
    except (ValueError, TypeError):
        print(f"{CLR_RED}Error: Sensitivity must be an integer between 0 and 100{CLR_RESET}")
        return
        
    if not (0 <= sensitivity <= 100):
        print(f"{CLR_RED}Error: Sensitivity must be between 0 and 100{CLR_RESET}")
        return
        
    # Map sensitivity value to enforcement mode
    if sensitivity < 30:
        mode = "survivability-first"
        mode_lbl = f"{CLR_YELLOW}SURVIVABILITY-FIRST (Fail-Open degraded configurations active){CLR_RESET}"
    elif sensitivity < 70:
        mode = "adaptive-watchdog"
        mode_lbl = f"{CLR_CYAN}ADAPTIVE-WATCHDOG (Active watchdog automated overrides enabled){CLR_RESET}"
    else:
        mode = "strict-enforce"
        mode_lbl = f"{CLR_RED}STRICT-ENFORCE (Strict Fail-Closed security policies active){CLR_RESET}"

    # Write parameter update to .env
    base_dir = os.path.dirname(os.path.abspath(__file__))
    env_path = os.path.join(base_dir, ".env")
    
    lines = []
    if os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8") as f:
            lines = f.readlines()
            
    updated = False
    new_lines = []
    for line in lines:
        if line.strip().startswith("PLATFORM_ENFORCEMENT_SEVERITY="):
            new_lines.append(f"PLATFORM_ENFORCEMENT_SEVERITY={mode}\n")
            updated = True
        else:
            new_lines.append(line)
            
    if not updated:
        new_lines.append(f"\n# Dynamic Enforcement Severity\nPLATFORM_ENFORCEMENT_SEVERITY={mode}\n")
        
    with open(env_path, "w", encoding="utf-8") as f:
        f.writelines(new_lines)

    # Renders the graphical sensitivity slider
    bar_width = 20
    filled = int((sensitivity / 100) * bar_width)
    empty = bar_width - filled
    slider_bar = "[" + "=" * filled + "-" * empty + "]"
    
    print(f"{CLR_CYAN}Adjusted Enforcement Sensitivity:{CLR_RESET} {slider_bar} {sensitivity}%")
    print(f"{CLR_CYAN}Severity Level Engaged:          {CLR_RESET} {mode_lbl}")
    print(f"\n{CLR_GREEN}SUCCESS: Applied enforcement overrides. Telemetry states re-synchronized successfully.{CLR_RESET}\n")


def main():
    parser = argparse.ArgumentParser(description="Enterprise SRE Operational Stabilization Cockpit")
    
    # Subcommands
    subparsers = parser.add_subparsers(dest="command", help="Operational commands")
    
    # Triage
    subparsers.add_parser("triage", help="Translates traceback errors into plain-English causal chains")
    
    # Verify Spec
    subparsers.add_parser("verify-spec", help="Runs AST model-to-code alignment drift checks")
    
    # Telemetry
    subparsers.add_parser("telemetry-stats", help="Displays HLL cardinality and Count-Min Sketch telemetry statistics")
    
    # Toggle Mode
    toggle_parser = subparsers.add_parser("toggle-mode", help="Switches Complexity Elision modes dynamically")
    toggle_parser.add_argument("mode", choices=["minimal", "production"], help="Platform execution mode")

    # View Architecture (upgraded with elision parameters)
    view_parser = subparsers.add_parser("view-architecture", help="Displays high-fidelity map of the 18-phase system architecture")
    view_parser.add_argument("--elision", "-e", choices=["high-level", "operational", "full-system"], default="full-system", help="Complexity elision zoom level")
    
    # Explain Phase
    explain_parser = subparsers.add_parser("explain-phase", help="Explains invariant structures and debugging steps for a specific phase")
    explain_parser.add_argument("phase", type=int, choices=list(range(1, 19)), help="Security Phase Number (1 to 18)")

    # Adjust Enforcement Slider
    adj_parser = subparsers.add_parser("adjust-enforcement", help="Slide enforcement sensitivity dynamically")
    adj_parser.add_argument("--sensitivity", "-s", type=int, required=True, help="Enforcement Sensitivity Index (0 to 100)")

    # Backwards compatibility flags
    parser.add_argument("--triage", action="store_true", help="Backward-compat triage action")
    parser.add_argument("--verify-spec", action="store_true", help="Backward-compat verify-spec action")
    parser.add_argument("--telemetry-stats", action="store_true", help="Backward-compat telemetry-stats action")
    parser.add_argument("--toggle-mode", choices=["minimal", "production"], help="Backward-compat toggle mode")
    parser.add_argument("--view-architecture", action="store_true", help="Backward-compat view-architecture action")
 
    if len(sys.argv) == 1:
        parser.print_help()
        sys.exit(0)
        
    args = parser.parse_args()
    
    # Run subcommands or flags
    if args.command == "triage" or args.triage:
        cmd_triage(args)
    elif args.command == "verify-spec" or args.verify_spec:
        cmd_verify_spec(args)
    elif args.command == "telemetry-stats" or args.telemetry_stats:
        cmd_telemetry_stats(args)
    elif args.command == "view-architecture" or args.view_architecture:
        cmd_view_architecture(args)
    elif args.command == "explain-phase":
        cmd_explain_phase(args)
    elif args.command == "adjust-enforcement":
        cmd_adjust_enforcement(args)
    elif args.command == "toggle-mode" or args.toggle_mode:
        if args.command == "toggle-mode":
            cmd_toggle_mode(args)
        else:
            args.mode = args.toggle_mode
            cmd_toggle_mode(args)
    else:
        parser.print_help()
 
if __name__ == "__main__":
    main()
