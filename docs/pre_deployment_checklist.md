# Pre-Deployment Production Checklist

**Status**: Must be 100% before ANY production deployment.  
**Owner**: Platform Engineering Lead  
**Last Updated**: $(date)

---

## ✅ Compute
- [ ] HPA configured: `minReplicas=2`, `maxReplicas=20`, CPU trigger at 70%
- [ ] VPA recommendations applied for memory limits
- [ ] Pod anti-affinity rules set (no two API replicas on same node)
- [ ] Deployment spans minimum 2 Availability Zones
- [ ] Graceful shutdown hooks configured (`terminationGracePeriodSeconds: 60`)
- [ ] Queue draining confirmed: workers finish in-flight tasks before shutdown

## ✅ Redis
- [ ] `appendonly yes` — AOF persistence enabled
- [ ] `maxmemory-policy allkeys-lru` confirmed
- [ ] Stream retention: `MAXLEN 100000` set on `stream:events:internal`
- [ ] Consumer lag alarm configured in Grafana (threshold: 10,000)
- [ ] Redis Sentinel / Redis Cluster HA validated
- [ ] Backup restore test completed within last 30 days

## ✅ Postgres
- [ ] Point-in-time recovery (PITR) backups enabled and tested
- [ ] All pending Alembic migrations applied and rollback tested
- [ ] Read replica health confirmed for analytics queries
- [ ] Connection pool sizing validated (`pgbouncer` pool_size appropriate for peak load)
- [ ] `pg_stat_statements` enabled and slow query log threshold set to 500ms

## ✅ Networking
- [ ] WAF rules enabled and tested (SQL injection, XSS, path traversal)
- [ ] CDN configured with cache-control headers validated
- [ ] Rate limiting: 100 req/min per API key enforced at gateway
- [ ] DDoS protection layer active (Cloudflare/AWS Shield)
- [ ] CSP headers confirmed via `SecurityHeadersMiddleware`
- [ ] CORS origins whitelist audited (no `*` in production)

## ✅ Security
- [ ] Dependency vulnerability scan clean (`pip-audit` / `safety check`)
- [ ] SBOM generated and stored
- [ ] No secrets in Git (`truffleHog` / `gitleaks` scan clean)
- [ ] Container images scanned (`trivy` — zero critical CVEs)
- [ ] RBAC penetration test completed
- [ ] JWT replay attack test passed

## ✅ Kill Switches
- [ ] All 9 kill switches tested via `services/ops/kill_switches.py`
- [ ] Admin API endpoint to toggle switches deployed and auth-protected
- [ ] On-call team briefed on kill switch procedures

## ✅ Observability
- [ ] Prometheus scraping all services
- [ ] Grafana dashboards reviewed by on-call team
- [ ] PagerDuty alerts configured for P0/P1 conditions
- [ ] Uptime monitoring active on `/health` endpoint
- [ ] Sentry DSN configured for all services

## ✅ Financial
- [ ] Hard org caps set for all enterprise tenants
- [ ] Token anomaly detector baseline calibrated
- [ ] Runaway terminator thresholds configured
- [ ] Provider reconciliation job scheduled (daily)
- [ ] Billing alert webhooks tested end-to-end

## ✅ DR Runbooks
- [ ] All 5 runbooks reviewed by on-call team
- [ ] Runbook access confirmed in incident bridge (Slack/PagerDuty)
- [ ] DR drill completed within last 90 days
