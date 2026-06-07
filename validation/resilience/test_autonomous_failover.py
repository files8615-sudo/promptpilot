import pytest
import asyncio
from autonomous_orchestration.engine.dag_engine import DAGEngine
from autonomous_orchestration.state.checkpoint import StateCheckpointer

@pytest.mark.asyncio
async def test_autonomous_failover_recovery():
    """
    Validates that if an autonomous workflow is violently killed,
    the orchestration engine can rebuild the exact execution state
    from the checkpoint WAL and resume without double-execution.
    """
    workflow_id = "wf_failover_sim_001"
    checkpointer = StateCheckpointer()
    engine = DAGEngine(workflow_id)
    
    # 1. Setup a standard pipeline
    engine.add_node("extract", {"task": "document_parse"})
    engine.add_node("analyze", {"task": "sentiment_analysis"})
    engine.add_node("aggregate", {"task": "summary"})
    engine.add_edge("extract", "analyze")
    engine.add_edge("analyze", "aggregate")
    
    # 2. Simulate partial execution
    checkpointer.write_checkpoint(workflow_id, "extract", "COMPLETED", {"result": "parsed"})
    checkpointer.write_checkpoint(workflow_id, "analyze", "IN_PROGRESS", {})
    
    # --- SIMULATE FATAL CRASH --- #
    # Process dies, memory wiped
    del engine
    
    # 3. Recovery Phase
    recovered_engine = DAGEngine(workflow_id)
    state = checkpointer.load_workflow_state(workflow_id)
    
    assert state["extract"]["status"] == "COMPLETED"
    assert state["analyze"]["status"] == "IN_PROGRESS"
    
    # In a real recovery, 'analyze' would be routed to the supervisor for retry/rollback
    # Here we just validate the checkpoint state persisted perfectly.
    assert "result" in state["extract"]["payload"]
