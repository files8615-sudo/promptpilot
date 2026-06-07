# Policy Execution Lifecycle

This document traces the lifecycle of an AI runtime request as it passes through the Enterprise Policy Engine.

## The Lifecycle

1. **Request Ingress & Context Assembly**
   - The API Gateway receives an AI execution request.
   - The Gateway assembles the `Evaluation Context`. This is a rich JSON document containing tenant data, user identity, budget status, and payload metadata.

2. **Policy Retrieval & Validation**
   - The Governance Service fetches the relevant compiled policy (AST envelope) from the database or cache.
   - The `PolicySigner.verify_and_extract()` method validates the Ed25519 signature. If validation fails, execution is aborted.

3. **Deterministic Evaluation**
   - The `PolicyEvaluator` receives the verified AST and the Context.
   - It executes the AST synchronously. Because the DSL is Turing-incomplete, evaluation time is strictly bounded (O(N) where N is the number of AST nodes).
   - The result is either `{"allowed": true}` or `{"allowed": false, "reasons": [...]}`.

4. **Action Governance**
   - If allowed, the request proceeds to the LLM Worker.
   - If denied, the request is blocked, and the rejection reasons are returned to the user.

5. **Audit Replay & What-If Analysis**
   - Every evaluation context and outcome is logged.
   - Administrators can use the `GovernanceSimulator` to run proposed (unsigned) policies against historical contexts to determine if the new policy would break existing workflows (Impact Analysis).
