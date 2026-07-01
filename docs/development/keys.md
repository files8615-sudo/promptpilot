# Security Hardening and Key Management

## Required
- Store all secrets in managed secret storage (not git).
- Rotate `SECRET_KEY`, provider keys, and payment keys every 90 days.
- Enforce strict CORS and tenant boundaries in production.
- Use Redis-backed rate limiting for multi-instance deploys.

## Input and Output Safety
- Validate and sanitize prompt input before analysis.
- Enforce max input length and reject malformed payloads.
- Keep audit trails for sensitive actions (billing, deletion, role changes).

## WAF and Network
- Place WAF before API ingress.
- Block suspicious IPs and bot patterns.
- Enable TLS end-to-end and HSTS on public domains.
