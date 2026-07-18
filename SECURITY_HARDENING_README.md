# Security & Privacy Hardening Implementation

🔒 **Status:** Core services implemented, integration pending  
📅 **Date:** July 12, 2026  
🎯 **Goal:** Production-grade security enhancements addressing critical audit findings

---

## Quick Start

### 1. Review the Reports

Start with these documents to understand what was implemented:

1. **[IMPLEMENTATION_SUMMARY.md](./IMPLEMENTATION_SUMMARY.md)** - High-level overview and integration tasks
2. **[PRIVACY_HARDENING_REPORT.md](./PRIVACY_HARDENING_REPORT.md)** - Complete technical documentation
3. **[DATA_RETENTION_REPORT.md](./DATA_RETENTION_REPORT.md)** - Retention policy details
4. **[SSRF_SECURITY_REPORT.md](./SSRF_SECURITY_REPORT.md)** - SSRF protection implementation

### 2. Run the Database Migration

```bash
# Review the migration first
cat alembic/versions/add_privacy_hardening_schema.py

# Run migration
alembic upgrade head

# Verify tables were created
psql $DATABASE_URL -c "\d legal_holds"
psql $DATABASE_URL -c "\d deletion_audit"
psql $DATABASE_URL -c "\d ai_provider_audit"
```

### 3. Configure Environment Variables

```bash
# Generate encryption master key (fallback only, use Vault in production)
python -c 'import secrets; print(f"ENVELOPE_MASTER_KEY={secrets.token_urlsafe(32)}")'

# Add to .env or .env.production
ENVELOPE_MASTER_KEY=<generated-key>

# Production: Use Vault instead
VAULT_ADDR=https://vault.prod.example.com
VAULT_ROLE=prompt-api
VAULT_TOKEN=<service-account-token>

# For GDPR deletion (Sentry integration)
SENTRY_AUTH_TOKEN=<api-token>
```

---

## What Was Implemented

### ✅ 1. Prompt Encryption (Envelope Encryption)
- **Files:** `services/encryption/envelope_encryption.py`, `services/prompt_encryption_service.py`
- **Tech:** AES-256-GCM with per-tenant DEKs, KEKs managed by Vault
- **Status:** Service ready, needs integration into prompt storage code

**Test it:**
```python
from services.prompt_encryption_service import get_prompt_encryption_service

svc = get_prompt_encryption_service()
encrypted = svc.encrypt_prompt_fields(
    raw_prompt="Test prompt",
    best_prompt=None,
    tenant_id="org_123"
)
decrypted = svc.get_prompt_with_fallback(analysis, "raw_prompt", "org_123")
```

---

### ✅ 2. AI Provider Privacy Controls
- **Files:** `services/privacy/consent_manager.py`
- **Tech:** Onboarding consent, workspace privacy modes, audit logging
- **Status:** Service ready, needs integration into LLM services

**Test it:**
```python
from services.privacy.consent_manager import get_consent_manager

mgr = get_consent_manager()
allowed, reason = await mgr.check_ai_processing_allowed(
    user_id="123",
    workspace_id=456
)
if not allowed:
    print(f"Blocked: {reason}")
```

---

### ✅ 3. Data Retention Policy Engine
- **Files:** `services/retention/retention_policy.py`, `workers/retention_cleanup_worker.py`
- **Tech:** Tiered retention (30d-730d), legal holds, auto-cleanup
- **Status:** Service ready, worker needs deployment

**Test it:**
```python
from services.retention.retention_policy import get_retention_engine

engine = get_retention_engine()
policy = engine.get_policy_for_user("user_123")
print(f"Retention: {policy.retention_days} days")

# Run cleanup (dry-run)
stats = await engine.cleanup_expired_prompts(dry_run=True)
print(f"Would delete: {stats['deleted']} prompts")
```

**Deploy worker:**
```bash
# One-shot (for cron)
python -m workers.retention_cleanup_worker --once

# Continuous mode
python -m workers.retention_cleanup_worker --interval 21600  # 6 hours

# Dry-run mode (test first)
python -m workers.retention_cleanup_worker --dry-run --once
```

---

### ✅ 4. Complete GDPR Deletion Orchestration
- **Files:** `services/gdpr/deletion_orchestrator.py`
- **Tech:** Multi-stage deletion (local + third-party), signed certificates
- **Status:** ✅ **Fully integrated** into `routers/users.py`

**Test it:**
```bash
# API test (use test account!)
curl -X DELETE https://api.promptpilot.ai/user/me/delete \
  -H "Authorization: Bearer $TOKEN"

# Response includes deletion certificate
{
  "status": "success",
  "deletion_id": "abc123xyz",
  "erasure_certificate_id": "DEL-abc123xyz",
  "third_party_status": {
    "stripe": "completed",
    "razorpay": "queued",
    "sentry": "completed"
  }
}
```

---

### ✅ 5. SSRF Protection
- **Files:** `services/security/ssrf_protection.py`
- **Tech:** 3-layer validation (hostname, IP, domain allowlist), DNS rebinding prevention
- **Status:** Service ready, needs integration into HTTP clients

**Test it:**
```python
from services.security.ssrf_protection import validate_url, SSRFProtectionError

# Should pass
validate_url("https://api.openai.com/v1/chat/completions")

# Should block
try:
    validate_url("http://169.254.169.254/latest/meta-data/")
except SSRFProtectionError as e:
    print(f"Blocked: {e}")
```

**Integrate:**
```python
from services.security.ssrf_protection import SSRFSafeAsyncTransport

# Replace all httpx.AsyncClient() with:
async with httpx.AsyncClient(transport=SSRFSafeAsyncTransport()) as client:
    response = await client.get(url)
```

---

## Integration Tasks (Critical Path)

### Priority 1: Database Migration ⏰ 1 hour
```bash
alembic upgrade head
```

### Priority 2: Prompt Encryption Integration ⏰ 2 days
**Files to modify:**
- `database/service.py` → `save_prompt_analysis()`
- `routers/optimize.py` → Prompt retrieval

**Example:**
```python
# In save_prompt_analysis()
from services.prompt_encryption_service import get_prompt_encryption_service

enc_svc = get_prompt_encryption_service()
encrypted = enc_svc.encrypt_prompt_fields(
    raw_prompt=req_data["raw_prompt"],
    best_prompt=res_data.get("best_prompt"),
    tenant_id=tenant_key
)

analysis = PromptAnalysis(
    raw_prompt=req_data["raw_prompt"],  # Keep for backward compat
    encrypted_raw_prompt=encrypted.get("encrypted_raw_prompt"),
    encrypted_best_prompt=encrypted.get("encrypted_best_prompt"),
    encryption_version="v2",
    # ...
)
```

### Priority 3: LLM Service Integration ⏰ 2 days
**Files to modify:**
- `services/llm/openai_service.py`
- `services/llm/anthropic_service.py`
- `services/llm/gemini_service.py`
- `services/llm/groq_service.py`

**Changes:**
1. Add SSRF protection: `SSRFSafeAsyncTransport()`
2. Add consent check: `consent_manager.check_ai_processing_allowed()`
3. Add audit logging: Insert into `ai_provider_audit` table

### Priority 4: Payment Service Integration ⏰ 1 day
**Files to modify:**
- `routers/payments.py`
- `routers/billing.py`

**Changes:**
```python
from services.security.ssrf_protection import SSRFSafeSyncTransport
import stripe

stripe.default_http_client = httpx.Client(transport=SSRFSafeSyncTransport())
```

### Priority 5: Deploy Retention Worker ⏰ 1 day
```bash
# Deploy to Kubernetes
kubectl apply -f k8s/cronjobs/retention-cleanup.yaml

# Or as systemd service
sudo systemctl enable retention-cleanup.service
sudo systemctl start retention-cleanup.service
```

---

## Testing

### Unit Tests
```bash
pytest tests/services/encryption/
pytest tests/services/security/
pytest tests/services/privacy/
pytest tests/services/retention/
pytest tests/services/gdpr/
```

### Integration Tests
```bash
# Test encrypted prompts
pytest tests/integration/test_encrypted_prompts.py

# Test SSRF protection
pytest tests/integration/test_ssrf_protection.py

# Test GDPR deletion
pytest tests/integration/test_gdpr_deletion.py
```

### Manual Testing

**1. Prompt Encryption:**
```bash
# Create a prompt
curl -X POST https://api.promptpilot.ai/v1/optimize \
  -H "Authorization: Bearer $TOKEN" \
  -d '{"raw_prompt": "Test prompt", "audience": "developers"}'

# Verify encrypted in database
psql $DATABASE_URL -c "SELECT id, encrypted_raw_prompt IS NOT NULL, encryption_version FROM prompt_analyses ORDER BY created_at DESC LIMIT 1;"
```

**2. SSRF Protection:**
```bash
# Should succeed (approved domain)
curl -X POST https://api.promptpilot.ai/v1/test-external \
  -d '{"url": "https://api.openai.com/v1/models"}'

# Should fail (blocked IP)
curl -X POST https://api.promptpilot.ai/v1/test-external \
  -d '{"url": "http://169.254.169.254/"}'
# Expected: 400 Bad Request - SSRF attack detected
```

**3. Retention Cleanup:**
```bash
# Dry-run
python -m workers.retention_cleanup_worker --dry-run --once

# Check logs
tail -f logs/retention_cleanup.log
```

---

## Monitoring

### Prometheus Metrics

**Encryption:**
```promql
# Encryption success rate
rate(prompt_encryption_success_total[5m])

# Encryption errors
rate(prompt_encryption_failure_total[5m])
```

**SSRF Protection:**
```promql
# Blocked requests by reason
sum by (reason) (rate(ssrf_validation_blocked_total[5m]))

# Alert: High block rate (possible attack)
rate(ssrf_validation_blocked_total[5m]) > 10
```

**Retention:**
```promql
# Deleted prompts by plan
sum by (plan) (retention_cleanup_deleted_total)

# Legal hold skips
retention_cleanup_skipped_legal_hold_total
```

**GDPR Deletion:**
```promql
# Deletion requests
rate(gdpr_deletion_requests_total[1h])

# Failed third-party deletions
sum by (provider) (gdpr_deletion_third_party_failures_total)
```

### Grafana Dashboards

Import dashboards from `k8s/monitoring/dashboards/`:
- `security-hardening-overview.json`
- `encryption-metrics.json`
- `ssrf-protection.json`
- `retention-cleanup.json`

---

## Troubleshooting

### Issue: Encryption fails with "ENVELOPE_MASTER_KEY not set"
```bash
# Generate key
python -c 'import secrets; print(secrets.token_urlsafe(32))'

# Add to .env
echo "ENVELOPE_MASTER_KEY=<generated-key>" >> .env

# Restart service
systemctl restart prompt-api
```

### Issue: SSRF blocking legitimate domains
```bash
# Add to approved domains
from services.security.ssrf_protection import add_approved_domain
add_approved_domain("api.newprovider.com")

# Or edit directly in ssrf_protection.py
APPROVED_DOMAINS.append("api.newprovider.com")
```

### Issue: Retention cleanup not running
```bash
# Check CronJob status
kubectl get cronjobs retention-cleanup
kubectl logs job/retention-cleanup-<timestamp>

# Run manually
python -m workers.retention_cleanup_worker --once
```

### Issue: Third-party deletion failing
```bash
# Check deletion audit
psql $DATABASE_URL -c "SELECT * FROM deletion_audit WHERE third_party_status->>'stripe' = 'failed' ORDER BY created_at DESC LIMIT 10;"

# Check retry queue
redis-cli LRANGE deletion_queue:stripe 0 -1

# Manual retry (admin only)
python scripts/retry_failed_deletions.py --provider stripe
```

---

## Rollback Plan

### Rollback Encryption
```bash
# Revert code deployment
git revert <commit-hash>

# Plaintext fields still exist (backward compatible)
# Encrypted columns will be ignored

# Drop encrypted columns (optional, after verification)
alembic downgrade -1
```

### Rollback SSRF Protection
```bash
# Remove SSRFSafeTransport from HTTP clients
git revert <commit-hash>

# No database changes needed
```

### Rollback Retention Cleanup
```bash
# Stop worker
kubectl delete cronjob retention-cleanup

# No prompts are deleted yet (dry-run mode first)
```

---

## Security Checklist

Before going to production:

- [ ] Database migration completed
- [ ] Vault Transit backend configured (production)
- [ ] All LLM services use SSRF protection
- [ ] All payment services use SSRF protection
- [ ] Prompt encryption integrated into storage layer
- [ ] Retention cleanup worker deployed
- [ ] Monitoring dashboards configured
- [ ] PagerDuty alerts configured
- [ ] Penetration test passed
- [ ] Security team sign-off
- [ ] Legal team reviewed retention policies
- [ ] Privacy policy updated (user-facing)
- [ ] Terms of service updated (user-facing)

---

## Support

**Questions?**
- Slack: `#security-hardening`
- Email: security@promptpilot.ai

**On-Call:**
- PagerDuty: Security Engineering team
- Runbook: [Internal Wiki](https://wiki.promptpilot.ai/security/hardening)

---

## References

- **GDPR**: https://gdpr-info.eu/
- **OWASP SSRF**: https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html
- **NIST Encryption**: https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-175B.pdf
- **HashiCorp Vault**: https://www.vaultproject.io/docs/secrets/transit

---

**Last Updated:** 2026-07-12  
**Version:** 1.0  
**Owner:** Security Engineering Team
