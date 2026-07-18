# Production Hardening - Integration Checklist

**Version:** 1.0  
**Last Updated:** 2026-07-12  
**Owner:** Engineering Team

---

## Overview

This checklist tracks all remaining integration tasks to bring the production hardening implementation to completion. Use this document to coordinate work across teams.

**Progress:** 5/7 implementations complete (71%)  
**Remaining Work:** ~7 days of engineering time

---

## 🔴 Priority 0: Critical Path (Must Complete Week 1)

### Task 1: Database Migration
**Owner:** Backend Engineering  
**Time Estimate:** 1 hour  
**Status:** ⏳ Not Started

**Steps:**
- [ ] Review migration file: `alembic/versions/add_privacy_hardening_schema.py`
- [ ] Test migration in staging:
  ```bash
  # Connect to staging DB
  export DATABASE_URL=$STAGING_DATABASE_URL
  
  # Run migration
  alembic upgrade head
  
  # Verify tables created
  psql $DATABASE_URL -c "\d legal_holds"
  psql $DATABASE_URL -c "\d deletion_audit"
  psql $DATABASE_URL -c "\d ai_provider_audit"
  
  # Verify columns added
  psql $DATABASE_URL -c "\d prompt_analyses" | grep encrypted
  psql $DATABASE_URL -c "\d users" | grep consent
  ```
- [ ] Document any issues
- [ ] Run migration in production:
  ```bash
  export DATABASE_URL=$PRODUCTION_DATABASE_URL
  alembic upgrade head
  ```
- [ ] Verify production schema
- [ ] Update Slack `#engineering`: "✅ Privacy hardening schema migration complete"

**Dependencies:** None  
**Blocks:** All other integration tasks

**Verification:**
```sql
-- Verify all tables exist
SELECT table_name FROM information_schema.tables 
WHERE table_schema = 'public' 
AND table_name IN ('legal_holds', 'deletion_audit', 'ai_provider_audit');

-- Verify columns exist
SELECT column_name FROM information_schema.columns
WHERE table_name = 'prompt_analyses'
AND column_name IN ('encrypted_raw_prompt', 'encrypted_best_prompt', 'encryption_version');
```

---

### Task 2: Configure Encryption Keys
**Owner:** SRE  
**Time Estimate:** 2 hours  
**Status:** ⏳ Not Started

**Steps:**
- [ ] Generate envelope master key (fallback only):
  ```bash
  python -c 'import secrets; print(f"ENVELOPE_MASTER_KEY={secrets.token_urlsafe(32)}")'
  ```
- [ ] Store in AWS Secrets Manager (production):
  ```bash
  aws secretsmanager create-secret \
    --name prod/envelope-master-key \
    --secret-string '{"key":"<generated-key>"}'
  ```
- [ ] Update Kubernetes secrets:
  ```bash
  kubectl create secret generic encryption-keys \
    --from-literal=envelope-master-key=$(aws secretsmanager get-secret-value --secret-id prod/envelope-master-key --query SecretString --output text | jq -r .key) \
    --dry-run=client -o yaml | kubectl apply -f -
  ```
- [ ] Configure Vault (production only):
  ```bash
  # Enable Transit engine
  vault secrets enable transit
  
  # Create encryption key
  vault write -f transit/keys/prompt-encryption
  
  # Test encryption
  vault write transit/encrypt/prompt-encryption plaintext=$(echo "test" | base64)
  ```
- [ ] Update environment variables in deployment:
  ```yaml
  env:
  - name: ENVELOPE_MASTER_KEY
    valueFrom:
      secretKeyRef:
        name: encryption-keys
        key: envelope-master-key
  - name: VAULT_ADDR
    value: https://vault.prod.example.com
  ```
- [ ] Restart pods to load new config

**Dependencies:** Task 1 (migration)  
**Blocks:** Task 3 (prompt encryption integration)

**Verification:**
```python
# Test encryption service
from services.encryption.envelope_encryption import get_encryption_service

svc = get_encryption_service()
encrypted = svc.encrypt("test data", tenant_id="org_123")
decrypted = svc.decrypt(encrypted, tenant_id="org_123")
assert decrypted == "test data"
print("✅ Encryption service working")
```

---

### Task 3: Integrate Prompt Encryption
**Owner:** Backend Engineering  
**Time Estimate:** 2 days  
**Status:** ⏳ Not Started

**Files to Modify:**
- `database/service.py` (save_prompt_analysis function)
- `routers/optimize.py` (prompt retrieval)

**Steps:**

#### 3a. Update Prompt Storage
- [ ] Open `database/service.py`
- [ ] Find `save_prompt_analysis()` function
- [ ] Add encryption logic:
  ```python
  async def save_prompt_analysis(self, req_data, res_data, user_id, tenant_key):
      from services.prompt_encryption_service import get_prompt_encryption_service
      
      enc_svc = get_prompt_encryption_service()
      tenant_id = tenant_key or str(user_id)
      
      # Encrypt prompts
      encrypted = enc_svc.encrypt_prompt_fields(
          raw_prompt=req_data.get("raw_prompt"),
          best_prompt=res_data.get("best_prompt"),
          tenant_id=tenant_id
      )
      
      # Create analysis with both plaintext and encrypted
      analysis = PromptAnalysis(
          raw_prompt=req_data.get("raw_prompt"),  # Keep for backward compat
          best_prompt=res_data.get("best_prompt"),
          encrypted_raw_prompt=encrypted.get("encrypted_raw_prompt"),
          encrypted_best_prompt=encrypted.get("encrypted_best_prompt"),
          encryption_version="v2",
          # ... rest of fields
      )
      
      self.db.add(analysis)
      await self.db.commit()
      return analysis
  ```

#### 3b. Update Prompt Retrieval
- [ ] Open `routers/optimize.py` (or wherever prompts are retrieved)
- [ ] Find prompt display logic
- [ ] Add decryption:
  ```python
  from services.prompt_encryption_service import get_prompt_encryption_service
  
  enc_svc = get_prompt_encryption_service()
  
  # Get prompt with fallback
  raw_prompt = enc_svc.get_prompt_with_fallback(
      analysis,
      field_name="raw_prompt",
      tenant_id=tenant_id
  )
  
  best_prompt = enc_svc.get_prompt_with_fallback(
      analysis,
      field_name="best_prompt",
      tenant_id=tenant_id
  )
  ```

#### 3c. Test Encryption End-to-End
- [ ] Create test prompt via API
- [ ] Verify encrypted in database:
  ```sql
  SELECT id, encrypted_raw_prompt IS NOT NULL as is_encrypted, encryption_version
  FROM prompt_analyses
  ORDER BY created_at DESC
  LIMIT 1;
  ```
- [ ] Retrieve prompt via API
- [ ] Verify decryption works
- [ ] Test with legacy plaintext prompts (backward compatibility)

**Dependencies:** Tasks 1, 2  
**Blocks:** Production deployment

**Verification:**
```bash
# Create prompt
curl -X POST https://staging-api.promptpilot.ai/v1/optimize \
  -H "Authorization: Bearer $TOKEN" \
  -d '{"raw_prompt": "Test encryption", "audience": "developers"}' \
  | jq .id

# Check database
psql $DATABASE_URL -c "SELECT encrypted_raw_prompt IS NOT NULL FROM prompt_analyses WHERE id = <id>;"
# Should return: t (true)

# Retrieve prompt
curl -X GET https://staging-api.promptpilot.ai/v1/analyses/<id> \
  -H "Authorization: Bearer $TOKEN" \
  | jq .raw_prompt
# Should return: "Test encryption"
```

---

## 🟡 Priority 1: High Priority (Week 2)

### Task 4: Integrate SSRF Protection into LLM Services
**Owner:** Backend Engineering  
**Time Estimate:** 2 days  
**Status:** ⏳ Not Started

**Files to Modify:**
- `services/llm/openai_service.py`
- `services/llm/anthropic_service.py`
- `services/llm/gemini_service.py`
- `services/llm/groq_service.py`

**Steps:**

#### 4a. Update OpenAI Service
- [ ] Open `services/llm/openai_service.py`
- [ ] Import SSRF protection:
  ```python
  from services.security.ssrf_protection import SSRFSafeAsyncTransport
  from services.privacy.consent_manager import get_consent_manager
  import hashlib
  ```
- [ ] Update HTTP client:
  ```python
  async def generate_response(self, prompt, user_id, org_id, workspace_id, request_id):
      # Step 1: Check consent
      consent_mgr = get_consent_manager()
      allowed, reason = await consent_mgr.check_ai_processing_allowed(
          user_id=user_id,
          workspace_id=workspace_id
      )
      if not allowed:
          raise HTTPException(403, detail=reason)
      
      # Step 2: Make request with SSRF protection
      async with httpx.AsyncClient(transport=SSRFSafeAsyncTransport()) as client:
          response = await client.post(
              "https://api.openai.com/v1/chat/completions",
              headers={"Authorization": f"Bearer {settings.openai_api_key}"},
              json={"model": "gpt-4o", "messages": [{"role": "user", "content": prompt}]}
          )
      
      # Step 3: Audit log
      await self.db.execute(
          insert(AIProviderAudit).values(
              request_id=request_id,
              user_id=user_id,
              org_id=org_id,
              provider="openai",
              model="gpt-4o",
              prompt_hash=hashlib.sha256(prompt.encode()).hexdigest(),
              input_tokens=response.json()["usage"]["prompt_tokens"],
              output_tokens=response.json()["usage"]["completion_tokens"],
              cost_usd=self.calculate_cost(response.json()["usage"]),
          )
      )
      
      return response.json()
  ```

#### 4b. Repeat for Other Providers
- [ ] Update Anthropic service (same pattern)
- [ ] Update Gemini service (same pattern)
- [ ] Update Groq service (same pattern)

#### 4c. Test SSRF Protection
- [ ] Test legitimate request (should pass):
  ```bash
  curl -X POST https://staging-api.promptpilot.ai/v1/optimize \
    -H "Authorization: Bearer $TOKEN" \
    -d '{"raw_prompt": "Test", "model_provider": "openai"}'
  # Should succeed
  ```
- [ ] Test SSRF attack (should block):
  ```bash
  curl -X POST https://staging-api.promptpilot.ai/v1/test-external \
    -H "Authorization: Bearer $TOKEN" \
    -d '{"url": "http://169.254.169.254/latest/meta-data/"}'
  # Should return: 400 Bad Request - SSRF attack detected
  ```

**Dependencies:** Task 1 (migration for ai_provider_audit table)  
**Blocks:** Production deployment

**Verification:**
```sql
-- Check audit logs populated
SELECT COUNT(*) FROM ai_provider_audit WHERE created_at > NOW() - INTERVAL '1 hour';

-- Verify prompt hashes (not plaintext)
SELECT prompt_hash FROM ai_provider_audit LIMIT 5;
-- Should see: SHA-256 hashes (64 characters)
```

---

### Task 5: Integrate SSRF Protection into Payment Services
**Owner:** Backend Engineering  
**Time Estimate:** 1 day  
**Status:** ⏳ Not Started

**Files to Modify:**
- `routers/payments.py`
- `routers/billing.py`

**Steps:**
- [ ] Open `routers/payments.py`
- [ ] Import SSRF protection:
  ```python
  from services.security.ssrf_protection import SSRFSafeSyncTransport
  import stripe
  ```
- [ ] Configure Stripe to use SSRF-safe transport:
  ```python
  # At module level
  stripe.default_http_client = httpx.Client(transport=SSRFSafeSyncTransport())
  ```
- [ ] Repeat for Razorpay integration
- [ ] Test webhook processing (should still work)

**Dependencies:** Task 1  
**Blocks:** None (nice-to-have)

---

### Task 6: Deploy Retention Cleanup Worker
**Owner:** SRE  
**Time Estimate:** 1 day  
**Status:** ⏳ Not Started

**Steps:**

#### 6a. Create Kubernetes CronJob
- [ ] Create file `k8s/cronjobs/retention-cleanup.yaml`:
  ```yaml
  apiVersion: batch/v1
  kind: CronJob
  metadata:
    name: retention-cleanup
    namespace: production
  spec:
    schedule: "0 */6 * * *"  # Every 6 hours
    jobTemplate:
      spec:
        template:
          spec:
            containers:
            - name: cleanup-worker
              image: gcr.io/promptintel/api:latest
              command: ["python", "-m", "workers.retention_cleanup_worker", "--once"]
              env:
              - name: DATABASE_URL
                valueFrom:
                  secretKeyRef:
                    name: db-credentials
                    key: url
              - name: LOG_LEVEL
                value: "INFO"
              resources:
                requests:
                  memory: "256Mi"
                  cpu: "100m"
                limits:
                  memory: "512Mi"
                  cpu: "500m"
            restartPolicy: OnFailure
  ```
- [ ] Test in staging first (dry-run):
  ```bash
  kubectl apply -f k8s/cronjobs/retention-cleanup.yaml --namespace=staging
  
  # Trigger manual run
  kubectl create job --from=cronjob/retention-cleanup retention-cleanup-test --namespace=staging
  
  # Check logs
  kubectl logs job/retention-cleanup-test --namespace=staging
  ```
- [ ] Verify dry-run output
- [ ] Deploy to production:
  ```bash
  kubectl apply -f k8s/cronjobs/retention-cleanup.yaml --namespace=production
  ```
- [ ] Monitor first production run

#### 6b. Set Up Monitoring
- [ ] Create Grafana dashboard for retention metrics
- [ ] Configure PagerDuty alert:
  ```yaml
  - alert: RetentionCleanupErrors
    expr: rate(retention_cleanup_errors_total[1h]) > 0.1
    for: 5m
    severity: warning
  ```

**Dependencies:** Task 1 (migration)  
**Blocks:** None (can run independently)

**Verification:**
```bash
# Check CronJob exists
kubectl get cronjobs retention-cleanup --namespace=production

# Check last run
kubectl get jobs --namespace=production | grep retention-cleanup

# Check metrics
curl http://prometheus:9090/api/v1/query?query=retention_cleanup_deleted_total
```

---

## 🟢 Priority 2: Nice-to-Have (Week 3+)

### Task 7: Re-Encrypt Existing Plaintext Prompts
**Owner:** Backend Engineering  
**Time Estimate:** 1 day (scripting) + ongoing (background)  
**Status:** ⏳ Not Started

**Steps:**
- [ ] Create migration script `scripts/encrypt_existing_prompts.py`:
  ```python
  import asyncio
  from database.models import AsyncSessionLocal, PromptAnalysis
  from services.prompt_encryption_service import get_prompt_encryption_service
  from sqlalchemy import select
  
  async def encrypt_batch(batch_size=100):
      enc_svc = get_prompt_encryption_service()
      
      async with AsyncSessionLocal() as db:
          # Find plaintext prompts
          stmt = select(PromptAnalysis).where(
              PromptAnalysis.encrypted_raw_prompt.is_(None)
          ).limit(batch_size)
          
          result = await db.execute(stmt)
          analyses = result.scalars().all()
          
          for analysis in analyses:
              tenant_id = analysis.tenant_key or str(analysis.user_id)
              
              encrypted = enc_svc.encrypt_prompt_fields(
                  raw_prompt=analysis.raw_prompt,
                  best_prompt=analysis.best_prompt,
                  tenant_id=tenant_id
              )
              
              analysis.encrypted_raw_prompt = encrypted.get("encrypted_raw_prompt")
              analysis.encrypted_best_prompt = encrypted.get("encrypted_best_prompt")
              analysis.encryption_version = "v2"
          
          await db.commit()
          return len(analyses)
  
  if __name__ == "__main__":
      asyncio.run(encrypt_batch())
  ```
- [ ] Test on staging
- [ ] Run incrementally in production (avoid load spike):
  ```bash
  # Run every hour until complete
  */60 * * * * /app/venv/bin/python /app/scripts/encrypt_existing_prompts.py
  ```
- [ ] Monitor progress:
  ```sql
  SELECT 
    COUNT(*) as total,
    COUNT(encrypted_raw_prompt) as encrypted,
    ROUND(100.0 * COUNT(encrypted_raw_prompt) / COUNT(*), 2) as pct_encrypted
  FROM prompt_analyses;
  ```

**Dependencies:** Tasks 1, 2, 3  
**Blocks:** None (can run in background)

---

### Task 8: Enable Vault KEK Backend (Production Only)
**Owner:** SRE  
**Time Estimate:** 2 hours  
**Status:** ⏳ Not Started

**Steps:**
- [ ] Verify Vault is deployed and healthy
- [ ] Enable Transit engine (if not already):
  ```bash
  vault secrets enable transit
  ```
- [ ] Create service account for Kubernetes auth:
  ```bash
  vault auth enable kubernetes
  
  vault write auth/kubernetes/config \
    kubernetes_host="https://kubernetes.default.svc:443" \
    kubernetes_ca_cert=@/var/run/secrets/kubernetes.io/serviceaccount/ca.crt
  
  vault write auth/kubernetes/role/prompt-api \
    bound_service_account_names=prompt-api \
    bound_service_account_namespaces=production \
    policies=prompt-api-policy \
    ttl=24h
  ```
- [ ] Update deployment to use Vault:
  ```yaml
  env:
  - name: VAULT_ADDR
    value: https://vault.prod.example.com
  - name: VAULT_ROLE
    value: prompt-api
  # Remove ENVELOPE_MASTER_KEY (use Vault instead)
  ```
- [ ] Test encryption/decryption works with Vault
- [ ] Monitor Vault metrics

**Dependencies:** Tasks 1, 2, 3  
**Blocks:** None (LocalKMS fallback works)

---

### Task 9: Set Up Monitoring Dashboards
**Owner:** SRE  
**Time Estimate:** 1 day  
**Status:** ⏳ Not Started

**Steps:**
- [ ] Create Grafana dashboard: `security-hardening-overview.json`
- [ ] Add panels:
  - Encrypted prompts percentage
  - SSRF blocks per hour
  - AI provider audit logs count
  - Retention cleanup stats
  - Deletion requests count
- [ ] Import into Grafana:
  ```bash
  curl -X POST http://grafana:3000/api/dashboards/db \
    -H "Content-Type: application/json" \
    -d @k8s/monitoring/dashboards/security-hardening-overview.json
  ```
- [ ] Configure PagerDuty alerts
- [ ] Document dashboard for team

**Dependencies:** All integration tasks  
**Blocks:** None

---

## 📊 Progress Tracking

### Overall Status

| Priority | Tasks | Complete | In Progress | Not Started |
|----------|-------|----------|-------------|-------------|
| P0 (Critical) | 3 | 0 | 0 | 3 |
| P1 (High) | 3 | 0 | 0 | 3 |
| P2 (Nice-to-Have) | 3 | 0 | 0 | 3 |
| **Total** | **9** | **0** | **0** | **9** |

**Completion:** 0/9 tasks (0%)

### Weekly Goals

**Week 1 (July 15-19):**
- [ ] Complete all P0 tasks (3 tasks)
- Target: Database migration, encryption config, prompt encryption integration

**Week 2 (July 22-26):**
- [ ] Complete all P1 tasks (3 tasks)
- Target: SSRF integration, retention worker deployment

**Week 3+ (July 29+):**
- [ ] Complete P2 tasks as time allows
- Target: Re-encryption, Vault migration, monitoring

---

## 🚦 Deployment Gates

### Gate 1: Canary Deployment (5%)
**Required:**
- ✅ Task 1: Database migration
- ✅ Task 2: Encryption keys configured
- ✅ Task 3: Prompt encryption integrated
- ✅ Task 4: SSRF protection integrated
- ⚠️ Task 6: Retention worker deployed (dry-run)

### Gate 2: Staged Rollout (25% → 100%)
**Required:**
- ✅ All Gate 1 tasks
- ✅ Canary monitoring for 48 hours (no errors)
- ✅ Security team sign-off

### Gate 3: Production Complete
**Required:**
- ✅ All Gate 2 tasks
- ✅ Full rollout complete
- ⚠️ Task 7: Re-encryption in progress
- ⚠️ Task 8: Vault migration complete
- ⚠️ Task 9: Monitoring dashboards live

---

## 📝 Notes & Decisions

### Technical Decisions

**Decision 1: Keep plaintext columns during migration**
- **Rationale:** Backward compatibility, ability to rollback
- **Timeline:** Remove after 90 days of encrypted operation
- **Owner:** Backend Engineering

**Decision 2: Use onboarding consent (not per-request)**
- **Rationale:** User requirements specified no per-request consent
- **Compliance:** GDPR compliant via onboarding acceptance
- **Owner:** Legal, Product

**Decision 3: Vault in production, local KMS in dev/staging**
- **Rationale:** Cost optimization, simplified dev environment
- **Security:** Local KMS acceptable for non-prod
- **Owner:** SRE

### Open Questions

- [ ] **Q:** When to remove plaintext prompt columns?  
  **A:** TBD (pending 90-day encrypted operation)

- [ ] **Q:** Should we notify users about encryption migration?  
  **A:** TBD (pending Legal review)

- [ ] **Q:** Retention policy for Free tier: 30 days too aggressive?  
  **A:** TBD (pending Product review)

---

## 📞 Contact & Support

**Questions about integration?**
- Slack: `#security-hardening`
- Email: engineering@promptpilot.ai

**Blocked on a task?**
- Tag: `@security-team` in Slack
- Escalate: Engineering Lead

**Report issues:**
- GitHub: https://github.com/promptintel/api/issues
- Label: `security-hardening`

---

**Document Status:** ✅ Ready for use  
**Last Updated:** 2026-07-12  
**Next Review:** Weekly during integration  
**Owner:** Engineering Team
