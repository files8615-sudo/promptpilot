**Policy Enforcement Lifecycle**

1. Policy Authoring: rules authored in Rego (OPA) or declarative JSON.
2. Policy Publishing: policies deployed to Policy Gateway (or OPA bundle).
3. Request-time Evaluation: API Gateway submits decision request: {subject, tenant, action, resource, context}.
4. PDP Response: {allow: bool, advice:, obligations:}.
5. Enforcement: If allow, obligations (e.g., redact, mask, rate-limit) are applied; else reject with recorded reason.
6. Audit & Attestation: decisions and obligations are logged and included in the execution attestation.

Notes:
- The included `services.policy.gateway` is a stub to be replaced by a real PDP (OPA/Conftest) and should operate synchronously for enforcement-critical paths.
