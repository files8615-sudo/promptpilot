import asyncio
import os
import tempfile
import pytest
import zlib
from decimal import Decimal

# Import our systems under test
from services.coordination.hyperscale_coordinator import (
    StripedLockManager,
    WriteCoalescingPipeline,
    RaftConsensusCoordinator,
    CongestionAlert
)
from services.observability.operational_twin import (
    OperationalDigitalTwin,
    get_operational_twin
)
from formal_methods.correctness_governance import (
    CorrectnessGovernanceEngine
)
from telemetry.observability_economics import (
    ObservabilityEconomicsEngine
)
from services.explainability.explainability_engine import (
    ExplainabilityEngine
)

# ---------------------------------------------------------------------------
# 1. Hyperscale Coordination & Write-Coalescing Tests
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_striped_lock_manager_concurrency():
    # Instantiate with small stripe count for controlled testing
    manager = StripedLockManager(num_stripes=8, max_queue_depth=3)
    
    # 1. Get stripe index verifies modular SHA-256 routing
    idx1 = manager.get_stripe_index("tenant_a")
    idx2 = manager.get_stripe_index("tenant_b")
    assert 0 <= idx1 < 8
    assert 0 <= idx2 < 8
    
    # 2. Acquire and release striped lock
    acquired_idx = await manager.acquire_striped("tenant_a", timeout=1.0)
    assert acquired_idx == idx1
    assert manager._locks[idx1].locked() is True
    
    manager.release_striped("tenant_a")
    assert manager._locks[idx1].locked() is False
    assert manager._queue_depths[idx1] == 0

@pytest.mark.asyncio
async def test_striped_lock_manager_congestion_alert():
    manager = StripedLockManager(num_stripes=2, max_queue_depth=1)
    
    # Fill the stripe capacity to trigger congestion alert on next acquire
    await manager.acquire_striped("tenant_a")
    
    with pytest.raises(CongestionAlert):
        await manager.acquire_striped("tenant_a")
        
    # Cleanup
    manager.release_striped("tenant_a")

@pytest.mark.asyncio
async def test_write_coalescing_pipeline():
    pipeline = WriteCoalescingPipeline(flush_interval_ms=5.0, max_batch_size=10)
    pipeline.start()
    
    try:
        # Enqueue multiple updates concurrently
        tasks = [
            pipeline.enqueue_update("tenant_x", Decimal("10.50"), "credit"),
            pipeline.enqueue_update("tenant_x", Decimal("5.00"), "debit"),
            pipeline.enqueue_update("tenant_y", Decimal("100.00"), "credit"),
        ]
        
        results = await asyncio.gather(*tasks)
        
        # Verify batched outputs
        assert len(results) == 3
        for res in results:
            assert res["status"] == "success"
            assert res["batch_size"] > 0
            
        # Verify that updates for tenant_x were consolidated
        # credit 10.50 (+10.50) + debit 5.00 (-5.00) = +5.50
        assert results[0]["coalesced_delta"] == Decimal("5.50")
        assert results[1]["coalesced_delta"] == Decimal("5.50")
        assert results[2]["coalesced_delta"] == Decimal("100.00")
        
    finally:
        await pipeline.stop()

@pytest.mark.asyncio
async def test_raft_consensus_coordinator():
    coordinator = RaftConsensusCoordinator(nodes={"node_1", "node_2", "node_3"})
    entry = {"transaction_id": "tx_100", "amount": Decimal("45.00")}
    
    success = await coordinator.propose_entry(entry)
    assert success is True
    assert len(coordinator.log) == 1
    assert coordinator.log[0]["transaction_id"] == "tx_100"


# ---------------------------------------------------------------------------
# 2. Operational Twin & Dependency Intelligence Tests
# ---------------------------------------------------------------------------
def test_operational_digital_twin_topology():
    twin = OperationalDigitalTwin()
    
    # Verify core pre-seeded topology exists
    topology = twin.get_topology_map()
    assert len(topology) >= 9
    
    node_names = [node["name"] for node in topology]
    assert "api_gateway" in node_names
    assert "postgres_ledger" in node_names
    assert "redis_billing" in node_names
    
    # Add custom dynamic nodes and dependencies
    twin.add_node("custom_worker", "worker")
    assert "custom_worker" in twin.nodes
    
    success = twin.add_dependency("custom_worker", "postgres_ledger", "writes_audit_logs_to")
    assert success is True

def test_operational_digital_twin_incident_propagation():
    twin = OperationalDigitalTwin()
    
    # Trace cascade from postgres_ledger downstream
    incident = twin.analyze_incident_propagation("postgres_ledger")
    assert incident["root_cause_node"] == "postgres_ledger"
    assert incident["blast_radius_size"] >= 1
    
    impacted = [item["impacted_node"] for item in incident["downstream_impacted_systems"]]
    assert "process_pool_manager" in impacted

def test_operational_digital_twin_consistency_boundaries():
    twin = OperationalDigitalTwin()
    boundaries = twin.render_consistency_boundaries()
    
    assert "postgres_ledger" in boundaries["Strong_ACID_Boundary"]
    assert "nats_jetstream" in boundaries["Eventual_Consistency_Boundary"]
    assert "redis_cache" in boundaries["Volatile_Cache_Boundary"]


# ---------------------------------------------------------------------------
# 3. Continuous Model-Code Correctness Governance Tests
# ---------------------------------------------------------------------------
def test_correctness_governance_ledger_ast_verification():
    engine = CorrectnessGovernanceEngine()
    
    # 1. Create a compliant ledger file using strict Decimal
    compliant_code = """
from decimal import Decimal
def process_balance(balance: Decimal, delta: Decimal) -> Decimal:
    return balance + delta
"""
    # 2. Create a non-compliant file violating Decimal Math invariant
    violating_code = """
def process_balance(balance, delta):
    float_val = float(delta) # VIOLATION: direct float type
    return float_val / 2.0   # VIOLATION: binary division /
"""
    
    with tempfile.TemporaryDirectory() as tmpdir:
        compliant_path = os.path.join(tmpdir, "compliant_ledger.py")
        violating_path = os.path.join(tmpdir, "violating_ledger.py")
        
        with open(compliant_path, "w", encoding="utf-8") as f:
            f.write(compliant_code)
        with open(violating_path, "w", encoding="utf-8") as f:
            f.write(violating_code)
            
        # Verify AST checks
        success_compliant, violations_compliant = engine.verify_ledger_implementation(compliant_path)
        assert success_compliant is True
        assert len(violations_compliant) == 0
        
        success_violating, violations_violating = engine.verify_ledger_implementation(violating_path)
        assert success_violating is False
        assert len(violations_violating) >= 2
        assert any("float" in v for v in violations_violating)
        assert any("division" in v for v in violations_violating)

def test_correctness_governance_queue_ast_verification():
    engine = CorrectnessGovernanceEngine()
    
    compliant_queue_code = """
import asyncio
async def process_task(semaphore):
    async with semaphore:
        await asyncio.sleep(0.1)
"""
    violating_queue_code = """
async def process_task():
    # Missing lock/semaphore bounds
    pass
"""
    with tempfile.TemporaryDirectory() as tmpdir:
        compliant_path = os.path.join(tmpdir, "compliant_queue.py")
        violating_path = os.path.join(tmpdir, "violating_queue.py")
        
        with open(compliant_path, "w", encoding="utf-8") as f:
            f.write(compliant_queue_code)
        with open(violating_path, "w", encoding="utf-8") as f:
            f.write(violating_queue_code)
            
        success_compliant, violations_compliant = engine.verify_queue_invariant_safety(compliant_path)
        assert success_compliant is True
        
        success_violating, violations_violating = engine.verify_queue_invariant_safety(violating_path)
        assert success_violating is False
        assert len(violations_violating) == 1

def test_correctness_governance_drift_scorecard():
    engine = CorrectnessGovernanceEngine()
    
    with tempfile.TemporaryDirectory() as tmpdir:
        ledger_path = os.path.join(tmpdir, "ledger.py")
        queue_path = os.path.join(tmpdir, "queue.py")
        
        with open(ledger_path, "w", encoding="utf-8") as f:
            f.write("from decimal import Decimal\nbalance = Decimal('10.0')")
        with open(queue_path, "w", encoding="utf-8") as f:
            # Violating queue to test score calculations
            f.write("pass")
            
        mappings = {
            "ledger": ledger_path,
            "queue": queue_path
        }
        
        scorecard = engine.verify_model_code_drift(mappings)
        assert scorecard["verified_files_count"] == 1
        assert scorecard["failed_verification_count"] == 1
        assert scorecard["proof_coverage_score"] == 50.0
        assert scorecard["status"] == "diverged_model_drift"
        assert len(scorecard["invariant_violations"]) > 0


# ---------------------------------------------------------------------------
# 4. Telemetry Compression & Storage Economics Tests
# ---------------------------------------------------------------------------
def test_observability_economics_trace_compression():
    engine = ObservabilityEconomicsEngine(hot_retention_days=1, warm_retention_days=5)
    
    # Construct typical high-frequency positive spans (healthy middleware traces)
    raw_spans = [
        {"span_id": f"span_{i}", "trace_id": "trace_abc123", "component": "middleware", "latency_ms": 5.0, "has_error": False}
        for i in range(20)
    ]
    
    # Introduce one critical error span
    error_span = {"span_id": "span_err", "trace_id": "trace_abc123", "component": "database", "latency_ms": 150.0, "has_error": True}
    raw_spans.append(error_span)
    
    compressed, ratio = engine.compact_healthy_traces(raw_spans)
    assert len(compressed) > 0
    assert ratio < 1.0  # compression achieved
    
    # Decompress and verify error spans were retained completely
    decompressed = json_str = zlib.decompress(compressed).decode("utf-8")
    import json
    data = json.loads(decompressed)
    
    assert len(data) == 21
    error_retrieved = next(s for s in data if s.get("has_error") is True)
    assert error_retrieved["component"] == "database"
    assert error_retrieved["latency_ms"] == 150.0
    
    # Verify healthy span compaction formatting
    healthy_retrieved = next(s for s in data if s.get("status") == "compacted_healthy")
    assert "latency_ms" in healthy_retrieved
    assert "has_error" not in healthy_retrieved

def test_observability_economics_lifecycle_routing():
    engine = ObservabilityEconomicsEngine(hot_retention_days=3, warm_retention_days=30)
    data = b"compressed_trace_data_payload"
    
    tier_1 = engine.route_telemetry_lifecycle(data, age_days=2)
    assert tier_1 == "HOT_TIER"
    
    tier_2 = engine.route_telemetry_lifecycle(data, age_days=15)
    assert tier_2 == "WARM_TIER"
    
    tier_3 = engine.route_telemetry_lifecycle(data, age_days=45)
    assert tier_3 == "COLD_TIER"

def test_observability_economics_probabilistic_index_search():
    engine = ObservabilityEconomicsEngine()
    spans = [{"span_id": "s1", "trace_id": "trace_unique_id_999", "latency_ms": 10.0}]
    compressed, _ = engine.compact_healthy_traces(spans)
    
    assert engine.probabilistic_search_index("trace_unique_id_999", compressed) is True
    assert engine.probabilistic_search_index("trace_non_existent", compressed) is False


# ---------------------------------------------------------------------------
# 5. Operator Explainability & Human Factors Tests
# ---------------------------------------------------------------------------
def test_explainability_narrative_generation():
    engine = ExplainabilityEngine()
    
    # 1. Test database contention scenario
    db_contention_incident = {
        "failed_component": "postgres_ledger",
        "db_delay_ms": 2500.0,
        "lock_owner": "tenant_mega_1",
        "cascade_count": 4
    }
    
    narrative_1 = engine.generate_incident_narrative(db_contention_incident)
    assert "Alert: High contention detected" in narrative_1["incident_summary"]
    assert "blocked incoming debit/credit API requests" in narrative_1["causal_chain_narrative"]
    assert len(narrative_1["operator_oncall_recommendations"]) >= 2
    assert "lock-striping partition density" in narrative_1["operator_oncall_recommendations"][0]
    
    # 2. Test standard component outage scenario
    outage_incident = {
        "failed_component": "process_pool_manager",
        "error_message": "ResourceExhausted: thread allocation limits breached",
        "cascade_count": 0
    }
    
    narrative_2 = engine.generate_incident_narrative(outage_incident)
    assert "process_pool_manager" in narrative_2["causal_chain_narrative"]
    assert "breached" in narrative_2["causal_chain_narrative"]
    assert "Inspect container/pod logs" in narrative_2["operator_oncall_recommendations"][0]

def test_explainability_alert_prioritization():
    engine = ExplainabilityEngine()
    
    raw_alerts = [
        {"name": "gateway_timeout_alert", "source": "api_gateway", "severity": "high"},
        {"name": "lock_contention_warning", "source": "postgres_ledger", "severity": "critical"},
        {"name": "worker_lag_warning", "source": "process_pool_manager", "severity": "medium"},
    ]
    
    prioritized = engine.prioritize_alerts(raw_alerts)
    
    # Verify sorting brings critical root causes to the absolute top
    assert prioritized[0]["priority"] == "CRITICAL_ROOT_CAUSE"
    assert prioritized[0]["name"] == "lock_contention_warning"
    
    # Verify deprioritized symptoms end up at the bottom
    assert prioritized[-1]["priority"] == "DEPRIORITIZED_SYMPTOM"
    assert prioritized[-1]["name"] in ["gateway_timeout_alert", "worker_lag_warning"]


# ---------------------------------------------------------------------------
# 6. Phase 9: Complexity Elision & Ergonomics Tests
# ---------------------------------------------------------------------------
def test_complexity_elision_minimal_mode():
    """Verifies resource elision when PLATFORM_MODE is set to minimal."""
    from services.coordination.complexity_elision import is_minimal_mode, get_memory_lock, ComplexityElisionManager
    from services.redis_client_factory import get_redis_client, RedisPurpose
    
    # 1. Test environment detection
    os.environ["PLATFORM_MODE"] = "minimal"
    assert is_minimal_mode() is True
    
    # 2. Test shared mock Redis client retrieval under minimal mode
    mock_redis = ComplexityElisionManager.get_shared_redis()
    client = get_redis_client(RedisPurpose.CACHE)
    assert client is mock_redis
    
    # 3. Test memory lock acquisition eliding actual DB lock execution
    lock_context = get_memory_lock("test_elision_lock")
    assert lock_context.key == "test_elision_lock"
    
    # Cleanup env
    del os.environ["PLATFORM_MODE"]
    assert is_minimal_mode() is False

def test_statistical_lineage_hll_and_cms():
    """Verifies mathematical validity of HLL and CMS sketches for trillion-event economics."""
    from telemetry.observability_economics import StatisticalLineageAggregator
    
    aggregator = StatisticalLineageAggregator(depth=4, width=500, hll_p=6)
    
    # 1. Record a series of trace events across components
    trace_a = "trace_session_a"
    trace_b = "trace_session_b"
    
    aggregator.record_trace(trace_a, "api_gateway")
    aggregator.record_trace(trace_a, "postgres_ledger")
    aggregator.record_trace(trace_a, "postgres_ledger")  # twice to verify CMS hits count
    aggregator.record_trace(trace_b, "api_gateway")
    
    # 2. Check Count-Min Sketch frequency estimation
    freq_a_pg = aggregator.estimate_event_frequency(trace_a, "postgres_ledger")
    freq_a_gw = aggregator.estimate_event_frequency(trace_a, "api_gateway")
    freq_non_existent = aggregator.estimate_event_frequency(trace_a, "non_existent")
    
    assert freq_a_pg == 2
    assert freq_a_gw == 1
    assert freq_non_existent == 0
    
    # 3. Check HyperLogLog unique cardinality tracking
    unique_estimate = aggregator.estimate_unique_traces()
    # With 2 unique trace IDs registered, HLL estimation must estimate between 1 and 4 (including corrections)
    assert 1 <= unique_estimate <= 4

def test_spec_synchronizer_drift_detection(tmp_path):
    """Verifies that SpecSynchronizer correctly flags design-code variables drift."""
    from formal_methods.spec_synchronizer import SpecSynchronizer
    
    # Mock files setup
    py_content = """
# Mock quorum coordinator file
_LOCAL_REGION = "node1"
_PEER_REGIONS = ["node2", "node3"]
_ALL_REGIONS = [_LOCAL_REGION] + _PEER_REGIONS
_QUORUM_SIZE = len(_ALL_REGIONS) // 2 + 1
"""
    tla_content = """
---------------- MODULE active_active_consensus ----------------
Nodes == {"node1", "node2", "node3"}
Quorums == {{"node1", "node2"}, {"node2", "node3"}, {"node1", "node3"}}
================================================================
"""
    py_file = tmp_path / "quorum_coordinator.py"
    tla_file = tmp_path / "active_active_consensus.tla"
    
    py_file.write_text(py_content, encoding="utf-8")
    tla_file.write_text(tla_content, encoding="utf-8")
    
    synchronizer = SpecSynchronizer()
    
    # Assert alignment works correctly (no drift on matching nodes)
    os.environ["REGION"] = "node1"
    os.environ["PEER_REGIONS"] = "node2,node3"
    
    res_aligned = synchronizer.check_drift(str(py_file), str(tla_file))
    assert res_aligned["has_drift"] is False
    
    # Induce drift (change the local region)
    os.environ["REGION"] = "us-east"
    os.environ["PEER_REGIONS"] = "us-west,eu-central"
    
    res_drifted = synchronizer.check_drift(str(py_file), str(tla_file))
    assert res_drifted["has_drift"] is True
    assert res_drifted["nodes_drift"] is True
    
    # Check TLA+ patch generation outputs formatting
    patch = synchronizer.generate_tla_patch(res_drifted)
    assert "Nodes == {" in patch
    assert "Quorums == {" in patch
    assert '"us-east"' in patch
    assert '"us-west"' in patch
    
    # Cleanup env
    del os.environ["REGION"]
    del os.environ["PEER_REGIONS"]

def test_sre_cockpit_smoke_test():
    """Runs a complete command execution smoke test on the SRE Cockpit CLI dashboard."""
    import subprocess
    import sys
    
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cockpit_path = os.path.join(base_dir, "stabilization_cockpit.py")
    
    # Smoke test each cockpit CLI option
    commands = [
        [sys.executable, cockpit_path, "triage"],
        [sys.executable, cockpit_path, "verify-spec"],
        [sys.executable, cockpit_path, "telemetry-stats"],
        [sys.executable, cockpit_path, "toggle-mode", "minimal"],
    ]
    
    for cmd in commands:
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        assert result.returncode == 0
        assert len(result.stdout) > 0

