# Security Remediation Checklist
**Generated:** 2026-07-11  
**Status:** PENDING

---

## Phase 1: Emergency Response (24 hours)

### 1. API Key Rotation

- [ ] **Groq API Key**
  - [ ] Go to https://console.groq.com/keys
  - [ ] Delete key: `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`
  - [ ] Generate new key
  - [ ] Store in Vault: `vault kv put secret/prompt-intel/groq api_key="NEW_KEY"`
  - [ ] Verify: `curl -H "Authorization: Bearer NEW_KEY" https://api.groq.com/openai/v1/models`

- [ ] **OpenAI API Key**
  - [ ] Go to https://platform.openai.com/api-keys
  - [ ] Revoke key: `sk-proj-bA17UVKzdX...`
  - [ ] Create new key with minimal permissions
  - [ ] Store in Vault: `vault kv put secret/prompt-intel/openai api_key="NEW_KEY"`
  - [ ] Verify: `curl -H "Authorization: Bearer NEW_KEY" https://api.openai.com/v1/models`

- [ ] **Anthropic API Key**
  - [ ] Go to https://console.anthropic.com/
  - [ ] Delete key: `sk-ant-api03-jvXhf5H...`
  - [ ] Generate new key
  - [ ] Store in Vault: `vault kv put secret/prompt-intel/anthropic api_key="NEW_KEY"`
  - [ ] Verify: `curl -H "x-api-key: NEW_KEY" https://api.anthropic.com/v1/models`

- [ ] **Google Gemini API Key**
  - [ ] Go to https://aistudio.google.com/app/apikey
  - [ ] Revoke key: `AQ.Ab8RN6Iv57mQ...`
  - [ ] Create new API key
  - [ ] Store in Vault: `vault kv put secret/prompt-intel/gemini api_key="NEW_KEY"`

### 2. Database Credentials

- [ ] **Supabase Database**
  - [ ] Go to Supabase Dashboard → Settings → Database
  - [ ] Reset database password
  - [ ] Store in Vault: `vault kv put secret/prompt-intel/supabase db_password="NEW_PASSWORD"`
  - [ ] Update connection pooler with new password

- [ ] **Supabase JWT Secret**
  - [ ] Go to Supabase Dashboard → Settings → API → JWT Settings
  - [ ] Click "Reset JWT Secret" (⚠️ WILL INVALIDATE ALL TOKENS)
  - [ ] Store in Vault: `vault kv put secret/prompt-intel/supabase jwt_secret="NEW_SECRET"`
  - [ ] Coordinate downtime for token refresh

### 3. Redis Credentials

- [ ] **Upstash Redis**
  - [ ] Go to Upstash Dashboard
  - [ ] Navigate to instance: `cuddly-starling-111423`
  - [ ] Rotate password
  - [ ] Store in Vault: `vault kv put secret/prompt-intel/redis password="NEW_PASSWORD"`
  - [ ] Update all connection strings

### 4. Sentry Auth Token

- [ ] **Revoke Exposed Token**
  - [ ] Go to Sentry → Settings → Auth Tokens
  - [ ] Revoke: `sntryu_4cbc3b75490f93056e3ccbea4ac94df5...`
  
- [ ] **Create New Token**
  - [ ] Create new token with scope: `project:read` (CI/CD only)
  - [ ] Store in GitHub Secrets: `SENTRY_AUTH_TOKEN`
  - [ ] ⚠️ NEVER store in .env files

### 5. Git History Cleanup

- [ ] **Install BFG Repo-Cleaner**
  ```bash
  wget https://repo1.maven.org/maven2/com/madgag/bfg/1.14.0/bfg-1.14.0.jar
  ```

- [ ] **Clone Fresh Mirror**
  ```bash
  git clone --mirror https://github.com/YOUR_ORG/YOUR_REPO.git
  ```

- [ ] **Remove Secret Files**
  ```bash
  java -jar bfg-1.14.0.jar --delete-files '.env.local' YOUR_REPO.git
  java -jar bfg-1.14.0.jar --delete-files 'frontend/.env.local' YOUR_REPO.git
  java -jar bfg-1.14.0.jar --delete-files 'extension/.env' YOUR_REPO.git
  ```

- [ ] **Garbage Collection**
  ```bash
  cd YOUR_REPO.git
  git reflog expire --expire=now --all
  git gc --prune=now --aggressive
  ```

- [ ] **Force Push (COORDINATE WITH TEAM)**
  ```bash
  git push --force --all
  git push --force --tags
  ```

- [ ] **Team Notification**
  - [ ] Send notification to all team members
  - [ ] Instruct to delete local repos and re-clone

---

## Phase 2: Configuration Hardening (1 week)

### 6. Generate New Cryptographic Secrets

- [ ] **Run Secret Generation Script**
  ```bash
  bash scripts/rotate_all_secrets.sh
  ```

- [ ] **Store in Vault**
  ```bash
  vault kv put secret/prompt-intel/app \
    secret_key="..." \
    audit_log_hmac_secret="..." \
    capability_broker_secret="..." \
    sem_cache_hmac_secret="..." \
    request_signing_secret="..." \
    internal_service_hmac_secret="..." \
    aegis_master_key="..."
  ```

- [ ] **Verify Key Separation**
  - [ ] Confirm all secrets are unique
  - [ ] No two secrets share the same value

### 7. Generate RSA Keypair for JWT

- [ ] **Generate Keys**
  ```bash
  python scripts/generate_rsa_keys.py
  ```

- [ ] **Store Private Key in Vault**
  ```bash
  vault kv put secret/prompt-intel/jwt \
    private_key=@keys/private_key.pem \
    public_key=@keys/public_key.pem
  ```

- [ ] **Delete Local Keys**
  ```bash
  rm -rf keys/private_key.pem
  # Keep public_key.pem for production config
  ```

### 8. Update Environment Files

- [ ] **Copy Secure Template**
  ```bash
  cp .env.SECURE_TEMPLATE .env
  ```

- [ ] **Fill Production Values**
  - [ ] All API keys from Vault
  - [ ] All database credentials from Vault
  - [ ] All HMAC secrets from Vault
  - [ ] JWT public key from Vault

- [ ] **Verify No Placeholders**
  ```bash
  grep -E "CHANGE_ME|REPLACE_WITH|REQUIRED_" .env
  # Should return nothing
  ```

### 9. Update Production Configuration

- [ ] **.env.production**
  - [ ] Replace all `REPLACE_WITH_VAULT_SECRET` with Vault references
  - [ ] Ensure `STRIPE_SECRET_KEY` starts with `sk_live_`
  - [ ] Ensure `RAZORPAY_KEY_ID` starts with `rzp_live_`
  - [ ] Set `STRICT_CORS=true`
  - [ ] Set `ENABLE_LOADTEST_BYPASS=false`

- [ ] **.env.docker**
  - [ ] Update all secrets
  - [ ] Update database connection strings
  - [ ] Update Redis connection strings

- [ ] **.env.staging**
  - [ ] Update with staging-specific credentials
  - [ ] Use test API keys (`sk_test_`, `rzp_test_`)

### 10. Add Missing Environment Variables

- [ ] **Update .env.example** ✅ (Already done)
  - [x] `BETA_INVITE_SECRET`
  - [x] `BETA_INVITE_TTL_DAYS`
  - [x] `TELEMETRY_INGEST_KEY`
  - [x] `CHAOS_TOKEN`
  - [x] `FALCO_WEBHOOK_SECRET`

- [ ] **Update All Environment Files**
  - [ ] Add missing variables to `.env`
  - [ ] Add missing variables to `.env.production`
  - [ ] Add missing variables to `.env.staging`
  - [ ] Add missing variables to `.env.docker`

### 11. Validate Configuration

- [ ] **Run Validation Script**
  ```bash
  ENV_FILE=.env python scripts/validate_production_secrets.py
  ENV_FILE=.env.production python scripts/validate_production_secrets.py
  ENV_FILE=.env.staging python scripts/validate_production_secrets.py
  ```

- [ ] **Expected Result:** All validations pass with 0 critical issues

### 12. Update CI/CD Secrets

- [ ] **GitHub Actions Secrets**
  - [ ] `VITE_SENTRY_DSN`
  - [ ] `VITE_SUPABASE_URL`
  - [ ] `VITE_SUPABASE_ANON_KEY`
  - [ ] `SENTRY_AUTH_TOKEN` (new token)
  - [ ] `GROQ_API_KEY` (new key)
  - [ ] `OPENAI_API_KEY` (new key)
  - [ ] `DATABASE_URL` (new password)

- [ ] **Verify Secrets Injection**
  - [ ] Check `.github/workflows/deploy.yml`
  - [ ] Ensure all secrets are injected via `${{ secrets.* }}`

---

## Phase 3: Security Hardening (Ongoing)

### 13. Install Pre-Commit Hooks

- [ ] **Install Pre-Commit** ✅ (Config created)
  ```bash
  pip install pre-commit
  pre-commit install
  ```

- [ ] **Initialize Secrets Baseline**
  ```bash
  detect-secrets scan --baseline .secrets.baseline
  ```

- [ ] **Test Pre-Commit**
  ```bash
  pre-commit run --all-files
  ```

### 14. Enable GitHub Secret Scanning

- [ ] **Navigate to Settings**
  - [ ] Repository Settings → Security → Code security and analysis

- [ ] **Enable Features**
  - [ ] Secret scanning ✅
  - [ ] Push protection ✅
  - [ ] Dependency graph ✅
  - [ ] Dependabot alerts ✅

### 15. Implement Secret Rotation Policy

- [ ] **Create Rotation Schedule**
  - [ ] API Keys: Every 90 days
  - [ ] HMAC Secrets: Every 90 days
  - [ ] Database Passwords: Every 180 days
  - [ ] JWT Keys: Every 365 days

- [ ] **Setup Automated Reminders**
  - [ ] Calendar reminders for rotation
  - [ ] Monitor for expiration warnings

### 16. Add Production Validation

- [ ] **Update Startup Script**
  - [ ] Add `scripts/validate_production_secrets.py` to startup
  - [ ] Fail startup if placeholders detected in production

- [ ] **Example Integration:**
  ```python
  # In main.py or api.py
  import os
  if os.getenv("ENV") == "production":
      from scripts.validate_production_secrets import validate_production
      validate_production()  # Exits if validation fails
  ```

### 17. Deploy to Staging

- [ ] **Pre-Deployment**
  - [ ] Run validation script
  - [ ] Run test suite
  - [ ] Verify Vault connectivity

- [ ] **Deploy**
  - [ ] Deploy to staging environment
  - [ ] Verify application starts successfully
  - [ ] Check logs for errors

- [ ] **Post-Deployment**
  - [ ] Run smoke tests
  - [ ] Verify API endpoints
  - [ ] Check database connectivity
  - [ ] Verify LLM providers work

### 18. Deploy to Production

- [ ] **Pre-Deployment Checklist**
  - [ ] All Phase 1 items complete
  - [ ] All Phase 2 items complete
  - [ ] Staging deployment successful
  - [ ] Security team approval obtained
  - [ ] Rollback plan documented

- [ ] **Deploy**
  - [ ] Deploy to production environment
  - [ ] Monitor error rates
  - [ ] Monitor latency
  - [ ] Monitor cost metrics

- [ ] **Post-Deployment**
  - [ ] Verify application health
  - [ ] Run production smoke tests
  - [ ] Monitor logs for anomalies
  - [ ] Verify billing systems operational

---

## Verification

### Final Validation

- [ ] **Run Complete Audit**
  ```bash
  python scripts/validate_production_secrets.py
  ```

- [ ] **Expected Score:** 88/100 or higher

- [ ] **Sign-Off**
  - [ ] DevSecOps Engineer: _______________
  - [ ] Platform Lead: _______________
  - [ ] Security Team: _______________
  - [ ] Date: _______________

---

## Rollback Plan

If issues are discovered post-deployment:

1. **Immediate Rollback**
   ```bash
   kubectl rollout undo deployment/api
   ```

2. **Investigate Issue**
   - Check logs: `kubectl logs -l app=api --tail=100`
   - Check events: `kubectl get events --sort-by='.lastTimestamp'`

3. **Fix and Re-Deploy**
   - Fix configuration issue
   - Re-validate
   - Deploy again

---

## Success Criteria

✅ All secrets rotated  
✅ Git history cleaned  
✅ All placeholders replaced  
✅ Validation script passes  
✅ Staging deployment successful  
✅ Production deployment successful  
✅ No security alerts triggered  
✅ Application health metrics normal  

---

**Status:** [ ] IN PROGRESS  |  [ ] COMPLETE  
**Completed By:** _______________  
**Date Completed:** _______________
