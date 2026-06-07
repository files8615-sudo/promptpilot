**Attack Mitigation Plan**

Short-term (apply now):
- Disallow query-token WebSocket auth (mitigates token-leak via logs/referrers).
- Require capability tokens or signed tool invocations for extensions/tools.
- Add emergency kill switch middleware to stop executions quickly.

Medium-term:
- Replace sandbox stub with container/WASM-based enforced runtime.
- Integrate Policy Gateway with OPA and author governance rules.
- Harden signing keys storage in Vault and rotate automatically.

Monitoring & Incident Response:
- Alert on failed signature rates, policy denials, and abnormal execution counts.
- Expose an attestation audit view for forensics.
- Maintain playbooks for revoking compromised tool keys and enabling kill switch.
