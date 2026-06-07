import json
from policy_engine.dsl.parser import PolicyParser
from policy_engine.compiler.ast import compile_to_ast
from policy_engine.compiler.resolver import DependencyResolver
from policy_engine.crypto.signer import PolicySigner
from policy_engine.runtime.evaluator import PolicyEvaluator

sample_policy = """
policy EnterpriseCompliance {
    require if user.clearance >= 3
    deny if request.geo in ["NK", "IR"]
    allow if request.budget > 10.0 and tenant.tier == "enterprise"
}
"""

def test_engine():
    print("1. Parsing DSL...")
    parser = PolicyParser()
    raw_tree = parser.parse(sample_policy)
    
    print("2. Compiling AST...")
    ast_nodes = compile_to_ast(raw_tree.tree)
    
    print("3. Resolving Dependencies & Conflicts...")
    resolver = DependencyResolver(ast_nodes)
    conflicts = resolver.check_conflicts()
    if conflicts:
        print(f"Conflicts found: {conflicts}")
    optimized_ast = resolver.optimize()
    
    print("4. Cryptographically Signing AST...")
    signer = PolicySigner()
    # Serialize AST to string for signing
    import dataclasses
    ast_json = json.dumps([dataclasses.asdict(node) for node in optimized_ast])
    signed_envelope = signer.sign_policy(ast_json, version="1.0.0")
    print(f"Signed Envelope: {signed_envelope[:50]}...")
    
    print("5. Verifying Signature and Extracting AST...")
    verified_payload = signer.verify_and_extract(signed_envelope)
    
    print("6. Runtime Evaluation (Denied Case)...")
    # Restore AST objects
    from policy_engine.compiler.ast import PolicyAST
    restored_ast = [PolicyAST(**node) for node in json.loads(verified_payload["content"])]
    
    context_deny = {
        "user": {"clearance": 2}, # Fails require
        "request": {"geo": "US", "budget": 100.0},
        "tenant": {"tier": "enterprise"}
    }
    evaluator = PolicyEvaluator(context_deny)
    res = evaluator.evaluate(restored_ast[0])
    print(f"Result (Deny): {res}")
    
    print("7. Runtime Evaluation (Allowed Case)...")
    context_allow = {
        "user": {"clearance": 5}, # Passes require
        "request": {"geo": "US", "budget": 100.0}, # Passes deny, passes allow
        "tenant": {"tier": "enterprise"}
    }
    evaluator_allow = PolicyEvaluator(context_allow)
    res_allow = evaluator_allow.evaluate(restored_ast[0])
    print(f"Result (Allow): {res_allow}")

if __name__ == "__main__":
    test_engine()
