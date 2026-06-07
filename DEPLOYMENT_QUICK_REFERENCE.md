# 🚀 DEPLOYMENT QUICK REFERENCE CARD

**Last Updated:** June 7, 2026  
**Status:** 🟢 APPROVED

---

## ✅ PRE-FLIGHT CHECKLIST (5 minutes)

```bash
# 1. Verify all gaps fixed
python scripts/verify_deployment_readiness.py

# 2. Run billing tests
pytest tests/billing/ -v

# 3. Check database plan prices
python scripts/check_db_plans.py

# Expected output:
# ✅ STARTER: ₹99.00
# ✅ PRO: ₹599.00
# ✅ TEAM: ₹1999.00
```

**Exit Criteria:** All checks pass ✅

---

## 📋 STAGING DEPLOYMENT (2 hours)

```bash
# 1. Deploy
cd deploy
docker-compose -f docker-compose.staging.yml up -d

# 2. Health check
curl https://staging.api.yourapp.com/health

# 3. Smoke tests
python scripts/smoke_tests.py --env=staging

# 4. Load test (5 min, 50 users)
cd loadtest
k6 run --vus 50 --duration 5m concurrent_5k.js
```

**Exit Criteria:**
- ✅ All services healthy
- ✅ p95 latency < 900ms
- ✅ Error rate < 1%
- ✅ BYOK free users blocked at 51 requests

---

## 🚀 PRODUCTION CANARY (24 hours)

### Phase 1: 5% Traffic (Hours 0-4)
```bash
kubectl apply -f k8s/canary/deployment-5pct.yaml
watch kubectl get pods -l app=api
```

**Monitor:** Error rate, latency, billing accuracy

### Phase 2: 25% Traffic (Hours 4-12)
```bash
kubectl apply -f k8s/canary/deployment-25pct.yaml
```

### Phase 3: 100% Traffic (Hours 12-24)
```bash
kubectl apply -f k8s/production/deployment-full.yaml
```

---

## ⚠️ ROLLBACK (< 5 minutes)

```bash
# Emergency rollback
kubectl rollout undo deployment/api

# Verify rollback
kubectl rollout status deployment/api

# Check billing integrity
python scripts/verify_billing_audit.py --since="1 hour ago"
```

**Rollback Triggers:**
- Error rate > 2%
- p95 latency > 1500ms
- Billing miscalculation
- Customer payment issues

---

## 📊 MONITORING DASHBOARD

**Key Metrics:**

| Metric | Healthy | Warning | Critical |
|--------|---------|---------|----------|
| Error Rate | < 0.5% | 0.5-2% | > 2% |
| p95 Latency | < 600ms | 600-900ms | > 900ms |
| DB Connections | < 70 | 70-90 | > 90 |
| Redis Latency | < 5ms | 5-10ms | > 10ms |

**Dashboards:**
- Grafana: `https://grafana.yourapp.com/d/production`
- Sentry: `https://sentry.io/organizations/yourapp/issues/`

---

## 💰 BILLING VERIFICATION

```bash
# Daily check (first week)
python scripts/verify_billing_audit.py --since="24 hours ago"

# Verify plan prices
SELECT code, price_inr FROM plans WHERE active = true;
# Expected:
# starter  | 99.00
# pro      | 599.00
# team     | 1999.00
```

---

## 🔐 SECURITY CHECKLIST

- [x] Secrets in environment (not in code)
- [x] HTTPS enforced
- [x] CORS configured
- [x] Rate limiting active
- [x] API keys hashed (SHA-256)
- [x] Audit logs enabled

---

## 📞 EMERGENCY CONTACTS

| Role | Contact | Response Time |
|------|---------|---------------|
| On-Call Engineer | [Phone/Slack] | 15 min |
| Tech Lead | [Phone] | 30 min |
| Database Admin | [Phone] | 30 min |
| Security Team | [Email] | 1 hour |

---

## 🐛 COMMON ISSUES & FIXES

### Issue: High DB connection count
```bash
# Check current connections
psql -c "SELECT count(*) FROM pg_stat_activity;"

# Restart API pods to reset pool
kubectl rollout restart deployment/api
```

### Issue: Redis connection timeout
```bash
# Check Redis health
redis-cli ping

# Restart Redis if needed
kubectl rollout restart statefulset/redis
```

### Issue: Billing calculation error
```bash
# Check recent ledger entries
python scripts/verify_billing_audit.py --user-id=USER_ID

# Manual reconciliation
python scripts/billing_reconciliation.py --date=TODAY
```

---

## 📝 POST-DEPLOYMENT TASKS

**Day 1:**
```bash
python scripts/verify_billing_audit.py --since="24 hours ago"
python reports/production_readiness_score.py
```

**Day 2:**
```bash
python scripts/verify_billing_audit.py --since="48 hours ago"
python reports/reliability_scorecard_generator.py
```

**Week 1:**
- Review Sentry error patterns
- Check margin by plan
- Customer feedback analysis
- Security audit

---

## ✅ SUCCESS CRITERIA

**Technical:**
- ✅ p95 latency < 900ms
- ✅ Error rate < 1%
- ✅ 99.9% uptime

**Business:**
- ✅ Zero billing disputes
- ✅ Margins > 85% on all plans
- ✅ BYOK free users properly limited

**Customer:**
- ✅ No payment failures
- ✅ Fast response times
- ✅ Support tickets < 5/day

---

## 🎯 QUICK COMMANDS

```bash
# Health check
curl https://api.yourapp.com/health

# Recent errors
tail -f logs/app.log | grep ERROR

# Database status
psql -c "SELECT version();"

# Redis status
redis-cli info stats

# Kubernetes pods
kubectl get pods -l app=api

# Recent billing entries
psql -c "SELECT * FROM billing_ledgers ORDER BY created_at DESC LIMIT 10;"
```

---

## 📚 DOCUMENTATION

| Document | Link |
|----------|------|
| Full Deployment Guide | `DEPLOYMENT_READY_FINAL.md` |
| Audit Report | `DEPLOYMENT_READINESS_AUDIT.md` |
| Executive Summary | `EXECUTIVE_SUMMARY.md` |
| Runbook | `INCIDENT_RUNBOOKS.md` |

---

**READY TO DEPLOY? LET'S GO! 🚀**

```bash
./scripts/deploy-production.ps1 --canary --percent=5
```
