**Threat Model**

- **Assets:** user data, tenant isolation boundaries, execution engines (jobs, extensions), code-edit surfaces, execution logs, attestation ledger, credentials and signing keys.
- **Actors:** authenticated users, extensions (browser/native), third-party providers, internal services, malicious/compromised extensions, external attackers, insiders.
- **Adversary Goals:** remote code execution, data exfiltration across tenants, privilege escalation via extension/tool call, replayed or forged signed invocations, tamper with attestations, deny service via resource exhaustion.
- **Assumptions:** network path to backend is TLS; Redis or KMS may be occasionally unavailable; some clients are untrusted (browser extensions).
- **High-risk Threats:** leaking tokens via query params, implicit trust of extension subprotocols, unsigned tool invocations, filesystem access from user-supplied code, weak websocket auth leading to session hijack.

Mitigations implemented in this change set (concrete):
- Disallow query-param tokens on WebSockets; require Authorization header or capability tokens.
- Capability-scoped HS256 tokens for internal service tooling with minimal privileges.
- HMAC-signed tool invocation verification for any tool endpoints.
- Emergency kill switch middleware to short-circuit execution flows.
- Sandbox runner stub (tempdir + isolated process) for code-edit operations (upgrade path described).
- Policy enforcement gateway stub for pre-execution PDP evaluation.
- Attestation recorder that signs and stores execution metadata for audit.
