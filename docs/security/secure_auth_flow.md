**Secure Authentication & Authorization Flow**

1. Ingress: clients MUST present Authorization: Bearer <JWT> for user sessions. Service-to-service or tool calls MAY use capability tokens (HS256) scoped to capabilities.
2. WebSocket connections: query param tokens are forbidden. Use Authorization header or negotiated subprotocols that carry auth.bearer with token. Nonce-based replay protection is enforced when provided.
3. Token verification order: 1) JWKS-based JWTs (RS/ES) via `auth.verify_token`; 2) locally-issued capability tokens (`services.security.capability_tokens.verify_capability_token`).
4. Tool invocations: require HMAC-signed headers `X-Tool-Timestamp` and `X-Tool-Signature`. The server verifies freshness and signature before executing.
5. Policy check: before any privileged execution or file-system operation, call Policy Gateway to obtain allow/deny.
6. Attestation: upon execution, Sandbox Worker records signed attestation entry including tenant, subject, capabilities, policy decision, code hash, and execution outcome.
