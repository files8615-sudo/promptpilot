import asyncio
from autonomous_orchestration.engine.dag_engine import DAGEngine
from autonomous_orchestration.supervision.supervisor import SupervisorTree
from autonomous_orchestration.state.checkpoint import StateCheckpointer

async def dummy_agent_task(payload):
    # Simulate work
    await asyncio.sleep(0.1)
    if payload.get("should_crash"):
        raise RuntimeError("Agent hallucinated and crashed!")
    return f"Processed {payload['data']}"

def test_dag_resolution():
    print("1. Testing DAG Topological Sorting...")
    engine = DAGEngine(workflow_id="wf-test-01")
    engine.add_node("Agent_A", {"data": "Extract text"})
    engine.add_node("Agent_B", {"data": "Summarize text"})
    engine.add_node("Agent_C", {"data": "Translate text"})
    
    # A -> B, A -> C
    engine.add_edge("Agent_A", "Agent_B")
    engine.add_edge("Agent_A", "Agent_C")
    
    batches = engine.resolve_execution_order()
    print(f"Execution Batches: {batches}")
    assert batches == [['Agent_A'], ['Agent_B', 'Agent_C']]
    print("DAG Engine passed.\n")

async def test_supervision_and_recovery():
    print("2. Testing Supervisor Tree (Success Case)...")
    supervisor = SupervisorTree("Agent_X", max_retries=2)
    result = await supervisor.supervise_execution(dummy_agent_task, {"data": "good input", "should_crash": False})
    print(f"Result: {result}\n")
    
    print("3. Testing Supervisor Tree (Crash & Autonomous Rollback Case)...")
    # Pre-seed a checkpoint so rollback works
    checkpointer = StateCheckpointer()
    checkpointer.save_checkpoint("wf-crash-01", {"key": "val1"})
    
    supervisor_crash = SupervisorTree("Agent_Y", max_retries=2)
    # The supervisor will catch the crash, retry twice, then trigger the RecoveryWorkflow
    result = await supervisor_crash.supervise_execution(dummy_agent_task, {"data": "bad input", "should_crash": True, "workflow_id": "wf-crash-01"})
    print(f"Result after terminal failure: {result}")
    assert result["status"] == "RECOVERED_VIA_ROLLBACK"
    print("Supervisor & Recovery passed.\n")

if __name__ == "__main__":
    test_dag_resolution()
    asyncio.run(test_supervision_and_recovery())
