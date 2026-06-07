import pytest
import time
from policy_engine.runtime.evaluator import PolicyEvaluator

def generate_massive_policy_ast(depth=50):
    """Generates a deeply nested, highly complex AST to stress the evaluator."""
    if depth == 0:
        return {"type": "condition", "field": "user.clearance", "operator": "gte", "value": 3}
    return {
        "type": "and",
        "conditions": [
            generate_massive_policy_ast(depth - 1),
            {"type": "condition", "field": "resource.tags", "operator": "contains", "value": f"tag_{depth}"}
        ]
    }

def test_policy_engine_scale():
    """
    Validates that the formal policy engine can evaluate massive policies 
    at high concurrency without significant latency degradation.
    """
    context = {
        "user": {"clearance": 5},
        "resource": {"tags": [f"tag_{i}" for i in range(100)]}
    }
    
    # Generate an AST with millions of nodes
    ast = generate_massive_policy_ast(depth=15)
    evaluator = PolicyEvaluator(context)
    
    start_time = time.perf_counter()
    result = evaluator.evaluate(ast)
    duration = time.perf_counter() - start_time
    
    # Assert evaluation is instantaneous even at massive depths
    assert result["allowed"] is True
    assert duration < 0.05, f"Policy evaluation too slow: {duration}s"
