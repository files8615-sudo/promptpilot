# Multi-Tenant Enterprise Isolation

## Trust Boundaries
1. **API Perimeter**: JWT validation validates `tenant_id` claims.
2. **Database Layer (Postgres)**: Row-Level Security (RLS) policies enforce `tenant_id = current_setting('app.current_tenant')`.
3. **Cache Layer**: Redis namespaces `prefix:tenant_id:*`.

## Isolation Guarantees
- **Data Leakage**: Mathematically impossible via SQL injection due to RLS.
- **Token Bleed**: Telemetry and billing streams inject `tenant_id` at the edge gateway. 

## Shared Infra Risks
- **Noisy Neighbor**: Tenant A launching 100k agent loops saturates the FastAPI pods.
- **Mitigation**: Token bucket rate limiting applied *per tenant* at the NGINX/Gateway ingress before hitting FastAPI pods.