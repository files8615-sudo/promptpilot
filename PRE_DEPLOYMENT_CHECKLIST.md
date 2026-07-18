# 🚦 Pre-Deployment Checklist

**Project:** Security Hardening Implementation  
**Version:** 1.0  
**Date:** July 13, 2026  
**Use:** Check off items before each deployment stage

---

## 📋 Before ANY Deployment

### Code & Documentation
- [ ] All 33 files delivered and verified
- [ ] All code reviewed by security team
- [ ] All documentation complete and accessible
- [ ] Integration helper script tested
- [ ] Test files created and passing

### Team Alignment
- [ ] Engineering team briefed on integration tasks
- [ ] SRE team aware of deployment schedule
- [ ] Security team signed off on implementation
- [ ] Legal team approved retention policies
- [ ] Product team aware of changes

---

## 🧪 STAGING DEPLOYMENT CHECKLIST

### Pre-Deployment (Day -1)

#### Database
- [ ] Staging database backed up
- [ ] Migration file reviewed: `alembic/versions/add_privacy_hardening_schema.py`
- [ ] Dry-run migration tested locally
- [ ] Rollback procedure documented

#### Encryption Setup
- [ ] Envelope master key generated
- [ ] Key stored in staging secrets (Kubernetes/AWS)
- [ ] Vault configured (if applicable)
- [ ] Encryption service imports verified:
  ```bash
  python scripts/integration_helper.py --check-all
  ```

#### Environment Variables
- [ ] `DATABASE_URL` set correctly
- [ ] `ENVELOPE_MASTER_KEY` available (or Vault configured)
- [ ] `ENVIRONMENT=staging` set
- [ ] `LOG_LEVEL=DEBUG` set for verbose logging

### Deployment (Day 0)

#### Step 1: Database Migration
- [ ] Run migration in staging:
  ```bash
  export DATABASE_URL=$STAGING_DATABASE_URL
  alembic upgrade head
  ```
- [ ] Verify tables created:
  ```bash
  python scripts/integration_helper.py --verify-schema
  ```
- [ ] Check migration logs for errors
- [ ] Verify application starts successfully

#### Step 2: Deploy Code Changes
- [ ] Build Docker image with tag `staging`
- [ ] Deploy to staging Kubernetes namespace
- [ ] Verify pods start successfully:
  ```bash
  kubectl get pods -n staging
  ```
- [ ] Check logs for errors:
  ```bash
  kubectl logs -n staging deployment/prompt-api --tail=100
  ```

#### Step 3: Test Encryption
- [ ] Run encryption test:
  ```bash
  python scripts/integration_helper.py --test-encryption
  ```
- [ ] Create test prompt via API:
  ```bash
  curl -X POST https://staging-api.example.com/v1/optimize \
    -H "Authorization: Bearer $TOKEN" \
    -d '{"raw_prompt": "Test encryption"}'
  ```
- [ ] Verify encrypted in database:
  ```sql
  SELECT encrypted_raw_prompt IS NOT NULL, encryption_version
  FROM prompt_analyses 
  ORDER BY created_at DESC 
  LIMIT 1;
  ```
- [ ] Retrieve prompt and verify decryption works

#### Step 4: Test SSRF Protection
- [ ] Run SSRF test:
  ```bash
  python scripts/integration_helper.py --test-ssrf
  ```
- [ ] Test legitimate API call (should succeed):
  ```bash
  curl -X POST https://staging-api.example.com/v1/optimize \
    -d '{"raw_prompt": "Test", "model_provider": "openai"}'
  ```
- [ ] Test SSRF attack (should block):
  ```bash
  # This should return 400 Bad Request
  curl -X POST https://staging-api.example.com/v1/test-fetch \
    -d '{"url": "http://169.254.169.254/"}'
  ```

#### Step 5: Deploy Retention Worker
- [ ] Apply CronJob manifest:
  ```bash
  kubectl apply -f k8s/cronjobs/retention-cleanup-staging.yaml
  ```
- [ ] Verify CronJob created:
  ```bash
  kubectl get cronjob -n staging
  ```
- [ ] Trigger manual run for testing:
  ```bash
  kubectl create job --from=cronjob/retention-cleanup test-run -n staging
  ```
- [ ] Check job logs:
  ```bash
  kubectl logs job/test-run -n staging
  ```

### Post-Deployment Validation

#### Smoke Tests (15 minutes)
- [ ] Create prompt → Verify encrypted
- [ ] Retrieve prompt → Verify decrypted correctly
- [ ] Call LLM service → Verify SSRF protection active
- [ ] Check ai_provider_audit table populated
- [ ] Verify retention worker ran successfully

#### Integration Tests (30 minutes)
- [ ] Run full integration test suite:
  ```bash
  pytest tests/integration/ -v
  ```
- [ ] Verify all tests passing
- [ ] Check for any warnings or errors

#### Performance Check (15 minutes)
- [ ] Measure API latency (should be <1% increase)
- [ ] Check database CPU usage
- [ ] Monitor memory usage
- [ ] Verify no errors in logs

### Rollback Criteria
If ANY of these occur, rollback immediately:
- [ ] Error rate >1% above baseline
- [ ] API latency >20% above baseline  
- [ ] Critical bugs discovered
- [ ] Database migration failed
- [ ] Encryption/decryption failures

### Rollback Procedure
```bash
# Rollback database
alembic downgrade -1

# Or restore from backup
psql $DATABASE_URL < staging_backup.sql

# Rollback Kubernetes deployment
kubectl rollout undo deployment/prompt-api -n staging

# Delete CronJob
kubectl delete cronjob retention-cleanup -n staging
```

---

## 🚀 PRODUCTION DEPLOYMENT CHECKLIST

### Pre-Deployment (Week before)

#### Final Validation
- [ ] All staging tests passed for 1 week
- [ ] No critical issues found in staging
- [ ] Performance metrics acceptable in staging
- [ ] Security team final sign-off received
- [ ] Legal team final sign-off received
- [ ] Management approval received

#### Preparation
- [ ] Production database backed up (full backup)
- [ ] Rollback plan documented and rehearsed
- [ ] On-call engineer identified and available
- [ ] Communication plan finalized
- [ ] Customer notification sent (if applicable)

#### Production Environment Setup
- [ ] Production envelope master key generated
- [ ] Key stored in production secrets (AWS Secrets Manager)
- [ ] Vault Transit engine configured (production)
- [ ] Kubernetes service account configured
- [ ] All environment variables verified

### Deployment Schedule

#### Phase 1: Database Migration (Low-traffic window)
**Time:** 2 AM - 3 AM (or lowest traffic period)

- [ ] Enable maintenance mode (optional)
- [ ] Final database backup:
  ```bash
  pg_dump $PROD_DB_URL > prod_backup_$(date +%Y%m%d_%H%M%S).sql
  ```
- [ ] Run migration:
  ```bash
  export DATABASE_URL=$PRODUCTION_DATABASE_URL
  alembic upgrade head
  ```
- [ ] Verify schema:
  ```bash
  python scripts/integration_helper.py --verify-schema
  ```
- [ ] Disable maintenance mode
- [ ] Monitor for 30 minutes

**Success Criteria:**
- Migration completed in <5 minutes
- Zero errors in logs
- All tables and columns created
- Application remains responsive

#### Phase 2: Canary Deployment (5% Traffic)
**Time:** Day 1, 10 AM (business hours for monitoring)

- [ ] Deploy new version to canary pods:
  ```bash
  kubectl set image deployment/prompt-api-canary \
    api=gcr.io/promptintel/api:v2.0.0-hardened \
    -n production
  ```
- [ ] Route 5% traffic to canary
- [ ] Monitor metrics for 48 hours:
  - [ ] Error rate <0.1% above baseline
  - [ ] Latency <10% above baseline
  - [ ] CPU usage stable
  - [ ] Memory usage stable
  - [ ] Zero encryption failures
  - [ ] SSRF blocks logged (if any attacks)

**Rollback Trigger:**
- Error rate >0.5% above baseline
- Latency >20% above baseline
- Any critical errors

#### Phase 3: Staged Rollout (25% → 50% → 75% → 100%)
**Schedule:** 2 days per stage

**Day 3-4: 25% Traffic**
- [ ] Increase traffic to 25%
- [ ] Monitor for 48 hours
- [ ] Verify metrics stable
- [ ] Check encrypted prompts: >90% encrypted

**Day 5-6: 50% Traffic**
- [ ] Increase traffic to 50%
- [ ] Monitor for 48 hours
- [ ] Performance within SLA

**Day 7-8: 75% Traffic**
- [ ] Increase traffic to 75%
- [ ] Monitor for 48 hours
- [ ] Prepare for full rollout

**Day 9: 100% Traffic**
- [ ] Route all traffic to new version
- [ ] Monitor closely for 24 hours
- [ ] All metrics within SLA
- [ ] Zero critical issues

#### Phase 4: Deploy Retention Worker
**Time:** After 100% rollout successful

- [ ] Deploy production CronJob:
  ```bash
  kubectl apply -f k8s/cronjobs/retention-cleanup.yaml
  ```
- [ ] Verify schedule: Every 6 hours
- [ ] Monitor first 3 runs
- [ ] Check deletion audit logs

### Post-Deployment Validation

#### Immediate (Day 1)
- [ ] All new prompts encrypted (100%)
- [ ] Zero decryption failures
- [ ] SSRF protection active
- [ ] AI provider audit logs populating
- [ ] Retention worker running successfully

#### Week 1
- [ ] Performance baseline established
- [ ] No increase in errors
- [ ] Customer feedback positive
- [ ] Monitoring dashboards accurate

#### Week 2
- [ ] Security scan results clean
- [ ] Penetration test scheduled
- [ ] Documentation updated with learnings

### Success Metrics

#### Security
- [ ] **100% of new prompts encrypted**
- [ ] **0 SSRF bypass attempts successful**
- [ ] **0 encryption/decryption failures**
- [ ] **100% AI calls audited**

#### Performance  
- [ ] **API p50 latency:** <5% increase
- [ ] **API p99 latency:** <10% increase
- [ ] **Database CPU:** <5% increase
- [ ] **Error rate:** <0.1% increase

#### Business
- [ ] **Zero customer complaints**
- [ ] **Zero security incidents**
- [ ] **GDPR compliance:** 100%
- [ ] **Security score:** 92/100

---

## 📞 Contacts & Escalation

### On-Call Rotation
**Primary:** Engineering Lead  
**Secondary:** SRE Lead  
**Escalation:** CTO

### Communication Channels
- **Slack:** `#security-hardening`, `#incidents`
- **Email:** engineering@example.com
- **PagerDuty:** Security Hardening Deployment

### Emergency Rollback Contact
**Name:** [Engineering Manager]  
**Phone:** [Phone Number]  
**Slack:** @engineering-manager

---

## 📊 Deployment Status Tracking

### Staging
- [ ] Database migration
- [ ] Code deployment
- [ ] Encryption testing
- [ ] SSRF testing
- [ ] Worker deployment
- [ ] Integration tests
- [ ] 1 week stability

### Production
- [ ] Database migration
- [ ] Canary (5%) - 48 hours
- [ ] Rollout 25% - 48 hours
- [ ] Rollout 50% - 48 hours
- [ ] Rollout 75% - 48 hours
- [ ] Rollout 100% - 24 hours
- [ ] Worker deployment
- [ ] Final validation

---

## ✅ Sign-Off

### Staging Deployment
- [ ] **Engineering Lead:** _________________ Date: _______
- [ ] **Security Lead:** _________________ Date: _______
- [ ] **SRE Lead:** _________________ Date: _______

### Production Deployment
- [ ] **Engineering Manager:** _________________ Date: _______
- [ ] **Security Lead:** _________________ Date: _______
- [ ] **SRE Lead:** _________________ Date: _______
- [ ] **CTO:** _________________ Date: _______

---

**Document Version:** 1.0  
**Last Updated:** July 13, 2026  
**Next Review:** After staging deployment
