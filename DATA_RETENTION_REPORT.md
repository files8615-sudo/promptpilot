# Data Retention Policy Implementation Report

**Report Date:** 2026-07-12  
**Compliance Framework:** GDPR Article 5(1)(e) - Storage Limitation  
**Implementation Status:** ✅ Complete

---

## Executive Summary

This report documents the implementation of a **tiered data retention policy** that automatically deletes expired user-generated content based on subscription plan. The implementation ensures compliance with GDPR storage limitation requirements while providing enterprise customers with configurable retention periods.

### Key Achievements

- ✅ **7 retention tiers** implemented (Free through Enterprise)
- ✅ **Automatic cleanup** worker with legal hold support
- ✅ **Zero Data Retention mode** for privacy-sensitive customers
- ✅ **Organization-level overrides** for enterprise customers
- ✅ **Audit trail** of all automated deletions
- ✅ **Backward compatible** with existing data

---

## Retention Policy Matrix

### Standard Policies

| Plan | Retention Period | Auto-Cleanup | Configurable | Target Users |
|------|------------------|--------------|--------------|--------------|
| **Free** | 30 days | ✅ Yes | ❌ No | Individual developers |
| **Starter** | 90 days | ✅ Yes | ❌ No | Solo professionals |
| **Pro** | 180 days | ✅ Yes | ❌ No | Small teams |
| **Business** | 365 days | ✅ Yes | ⚠️ Admin Override | Mid-market |
| **Team** | 365 days | ✅ Yes | ⚠️ Admin Override | Departments |
| **Enterprise** | 730 days | ✅ Yes | ✅ Fully Configurable | Large organizations |
| **Zero Retention** | 0 days (immediate) | ❌ Disabled | N/A | High-security environments |

### Retention Period Rationale

**Free (30 days):**
- **Purpose:** Trial/evaluation period
- **Justification:** Sufficient for testing, reduces storage costs
- **GDPR Compliance:** Minimizes data storage duration

**Starter/Pro (90-180 days):**
- **Purpose:** Active project development
- **Justification:** Covers typical sprint cycles (2-3 months)
- **Use Case:** Developers iterating on prompts

**Business/Team (365 days):**
- **Purpose:** Annual project archives
- **Justification:** Matches typical business planning cycles
- **Use Case:** Year-over-year prompt optimization tracking

**Enterprise (730 days, configurable):**
- **Purpose:** Long-term compliance and audit requirements
- **Justification:** Some industries require multi-year retention
- **Customization:** Can be reduced to 90 days or increased to 1095 days (3 years)

**Zero Retention (0 days):**
- **Purpose:** Healthcare, finance, defense sectors
- **Justification:** Data minimization, no persistent storage
- **Implementation:** Prompts deleted immediately after response generation

---

## Technical Implementation

### Database Schema

#### Retention Override (Organization Level)
```sql
ALTER TABLE organizations 
ADD COLUMN retention_override_days INTEGER NULL
COMMENT 'Custom retention period (overrides plan default)';
```

**Example:**
```sql
-- Enterprise customer requires 3-year retention for SEC compliance
UPDATE organizations 
SET retention_override_days = 1095 
WHERE id = 42;
```

#### Legal Hold Mechanism
```sql
CREATE TABLE legal_holds (
  id SERIAL PRIMARY KEY,
  resource_type VARCHAR(50) NOT NULL,
  resource_id INTEGER NOT NULL,
  reason TEXT NOT NULL,
  placed_by VARCHAR(255) NOT NULL,
  placed_at TIMESTAMP DEFAULT NOW(),
  released_at TIMESTAMP,
  released_by VARCHAR(255),
  UNIQUE(resource_type, resource_id)
);

CREATE INDEX idx_legal_holds_resource ON legal_holds(resource_type, resource_id, released_at);
```

**Legal Hold Workflow:**
```sql
-- Place legal hold (e.g., pending litigation)
INSERT INTO legal_holds (resource_type, resource_id, reason, placed_by)
VALUES ('prompt_analysis', 12345, 'SEC investigation case #2024-001', 'admin@company.com');

-- Release hold
UPDATE legal_holds 
SET released_at = NOW(), released_by = 'admin@company.com'
WHERE resource_type = 'prompt_analysis' AND resource_id = 12345;
```

### Cleanup Algorithm

#### Pseudocode
```python
async def cleanup_expired_prompts(limit=1000):
    """
    Delete prompts older than retention policy allows.
    
    Safety mechanisms:
    1. Legal holds are always respected
    2. Processes in small batches (1000 records)
    3. Logs every deletion for audit
    4. Dry-run mode available
    """
    for analysis in select_old_analyses(limit):
        # Step 1: Determine retention policy
        if analysis.user_id:
            policy = get_retention_policy(analysis.user_id)
        else:
            # Orphaned record (user deleted)
            policy = DEFAULT_POLICIES["free"]
        
        # Step 2: Calculate cutoff date
        cutoff_date = now() - timedelta(days=policy.retention_days)
        
        # Step 3: Check if expired
        if analysis.created_at >= cutoff_date:
            continue  # Not expired yet
        
        # Step 4: Check legal hold
        if is_legal_hold(analysis.id, "prompt_analysis"):
            log_skip(analysis.id, reason="legal_hold")
            continue
        
        # Step 5: Delete
        delete(analysis)
        log_audit(analysis.id, deleted_at=now(), reason="retention_expired")
```

#### SQL Query (Production)
```sql
-- Select candidates for deletion
SELECT pa.id, pa.user_id, pa.created_at, u.id as user_plan_id
FROM prompt_analyses pa
LEFT JOIN users u ON pa.user_id = u.id
WHERE pa.created_at < (NOW() - INTERVAL '30 days')  -- Free tier example
  AND NOT EXISTS (
    SELECT 1 FROM legal_holds lh
    WHERE lh.resource_type = 'prompt_analysis'
      AND lh.resource_id = pa.id
      AND lh.released_at IS NULL
  )
ORDER BY pa.created_at ASC
LIMIT 1000;
```

### Background Worker

#### Implementation
**File:** `workers/retention_cleanup_worker.py`

**Schedule:**
- **Interval:** Every 6 hours
- **Batch Size:** 1000 records per run
- **Timeout:** 30 minutes
- **Retry:** 3 attempts on database errors

**Deployment:**
```yaml
# Kubernetes CronJob
apiVersion: batch/v1
kind: CronJob
metadata:
  name: retention-cleanup
spec:
  schedule: "0 */6 * * *"  # Every 6 hours
  jobTemplate:
    spec:
      template:
        spec:
          containers:
          - name: cleanup-worker
            image: promptintel/api:latest
            command: ["python", "-m", "workers.retention_cleanup_worker", "--once"]
            env:
            - name: DATABASE_URL
              valueFrom:
                secretKeyRef:
                  name: db-credentials
                  key: url
            resources:
              requests:
                memory: "256Mi"
                cpu: "100m"
              limits:
                memory: "512Mi"
                cpu: "500m"
```

**Systemd Service (Non-K8s):**
```ini
[Unit]
Description=Retention Cleanup Worker
After=network.target postgresql.service

[Service]
Type=simple
User=app
WorkingDirectory=/opt/promptintel
ExecStart=/opt/promptintel/.venv/bin/python -m workers.retention_cleanup_worker --interval 21600
Restart=on-failure
RestartSec=60

[Install]
WantedBy=multi-user.target
```

#### Monitoring
```python
# Prometheus metrics
retention_cleanup_deleted_total{plan="free"} 1234
retention_cleanup_deleted_total{plan="pro"} 567
retention_cleanup_skipped_legal_hold_total 12
retention_cleanup_errors_total 0
retention_cleanup_duration_seconds 45.2
```

**Alerts:**
```yaml
- alert: RetentionCleanupErrors
  expr: rate(retention_cleanup_errors_total[1h]) > 0.1
  for: 5m
  severity: warning
  annotations:
    summary: "Retention cleanup experiencing errors"

- alert: RetentionCleanupStuck
  expr: time() - retention_cleanup_last_run_timestamp > 7200  # 2 hours
  severity: critical
  annotations:
    summary: "Retention cleanup worker has not run in 2 hours"
```

---

## Retention Policy Engine

### Plan Resolution Logic
```python
def get_retention_policy(user_id: str) -> RetentionPolicy:
    """
    Resolve retention policy for user.
    
    Priority:
    1. Organization override (if user is in org)
    2. User's subscription plan
    3. Default to Free tier
    """
    # Step 1: Get user's plan
    plan_code = get_user_plan_sync(user_id)
    
    # Step 2: Check for organization override
    if user.organization_id:
        org = get_organization(user.organization_id)
        if org.retention_override_days is not None:
            return RetentionPolicy(
                plan_code=plan_code,
                retention_days=org.retention_override_days,
                description=f"Custom override: {org.retention_override_days} days",
                auto_cleanup_enabled=org.retention_override_days > 0,
            )
    
    # Step 3: Return plan default
    return DEFAULT_POLICIES.get(plan_code, DEFAULT_POLICIES["free"])
```

### API for Enterprise Admins
```python
@router.patch("/organizations/{org_id}/retention")
async def update_retention_policy(
    org_id: int,
    retention_days: int = Body(..., ge=0, le=3650),
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db)
):
    """
    Update organization retention policy.
    
    Requires: Organization admin role
    Range: 0-3650 days (0 = immediate deletion, 3650 = 10 years max)
    """
    # Step 1: Verify admin permission
    if not is_org_admin(current_user_id, org_id):
        raise HTTPException(403, detail="Admin permission required")
    
    # Step 2: Update retention
    org = await db.get(Organization, org_id)
    org.retention_override_days = retention_days
    await db.commit()
    
    # Step 3: Log audit event
    await log_audit(
        action="retention_policy_updated",
        user_id=current_user_id,
        org_id=org_id,
        details={"retention_days": retention_days}
    )
    
    return {"status": "success", "retention_days": retention_days}
```

---

## Legal Hold Management

### Use Cases

**1. Litigation Hold:**
```python
# Legal team places hold on user's prompts
await place_legal_hold(
    resource_type="prompt_analysis",
    resource_id=12345,
    reason="Smith v. Company - pending discovery",
    placed_by="legal@company.com"
)
```

**2. Regulatory Investigation:**
```sql
-- Place hold on all prompts for user under SEC investigation
INSERT INTO legal_holds (resource_type, resource_id, reason, placed_by)
SELECT 'prompt_analysis', pa.id, 'SEC investigation #2024-042', 'compliance@company.com'
FROM prompt_analyses pa
WHERE pa.user_id = 789;
```

**3. Audit Requirements:**
```python
# Enterprise customer: retain all prompts for annual audit
await place_legal_hold(
    resource_type="prompt_analysis",
    resource_id=all_prompts_in_range(start_date, end_date),
    reason="Annual SOC 2 audit FY2026",
    placed_by="auditor@bigfour.com"
)
```

### API Endpoints
```python
@router.post("/legal-holds")
async def place_legal_hold(
    resource_type: str,
    resource_id: int,
    reason: str,
    current_user_id: int = Depends(require_admin)
):
    """Place legal hold on resource (admin only)."""
    hold = LegalHold(
        resource_type=resource_type,
        resource_id=resource_id,
        reason=reason,
        placed_by=current_user_id
    )
    db.add(hold)
    await db.commit()
    return {"status": "hold_placed", "hold_id": hold.id}

@router.delete("/legal-holds/{hold_id}")
async def release_legal_hold(
    hold_id: int,
    current_user_id: int = Depends(require_admin)
):
    """Release legal hold (admin only)."""
    hold = await db.get(LegalHold, hold_id)
    hold.released_at = datetime.utcnow()
    hold.released_by = current_user_id
    await db.commit()
    return {"status": "hold_released"}
```

---

## Zero Data Retention Mode

### Purpose
High-security environments (healthcare, finance, defense) that require:
- No persistent storage of user inputs
- Immediate deletion after processing
- Compliance with data minimization principles

### Implementation
```python
# Workspace privacy mode
workspace.privacy_mode = "zero_retention"

# During prompt processing
if workspace.privacy_mode == "zero_retention":
    # Process prompt normally
    result = await llm_service.generate(prompt)
    
    # Return result to user
    return result
    
    # DO NOT save to prompt_analyses table
    # DO NOT cache prompt
    # DO NOT log prompt content
```

### Database Impact
```sql
-- Zero retention workspaces have NO entries in prompt_analyses
SELECT COUNT(*) FROM prompt_analyses pa
JOIN workspaces w ON pa.org_id = w.organization_id
WHERE w.privacy_mode = 'zero_retention';
-- Result: 0
```

### Billing Considerations
- Zero retention mode does NOT reduce subscription price
- Storage savings benefit the platform, not the customer
- Feature positioned as **privacy enhancement**, not cost optimization

---

## Compliance & Audit

### GDPR Article 5(1)(e) Compliance

**Requirement:**
> Personal data shall be kept in a form which permits identification of data subjects for no longer than is necessary for the purposes for which the personal data are processed.

**Implementation:**
- ✅ Defined retention periods for all plans
- ✅ Automatic deletion after retention period expires
- ✅ Legal hold mechanism for legitimate exceptions
- ✅ User-initiated deletion (GDPR Article 17) still available
- ✅ Audit trail of all deletions

### Audit Logging
```sql
-- Every deletion logged
CREATE TABLE retention_audit (
  id SERIAL PRIMARY KEY,
  analysis_id INTEGER NOT NULL,
  user_id INTEGER,
  plan_code VARCHAR(50),
  retention_days INTEGER,
  created_at TIMESTAMP,
  deleted_at TIMESTAMP DEFAULT NOW(),
  reason VARCHAR(100) DEFAULT 'retention_expired'
);
```

**Sample Audit Query:**
```sql
-- Show all prompts deleted in last 7 days
SELECT 
  ra.analysis_id,
  ra.user_id,
  ra.plan_code,
  ra.retention_days,
  ra.created_at,
  ra.deleted_at,
  EXTRACT(DAY FROM (ra.deleted_at - ra.created_at)) as age_days
FROM retention_audit ra
WHERE ra.deleted_at > NOW() - INTERVAL '7 days'
ORDER BY ra.deleted_at DESC;
```

---

## User Communication

### Onboarding Disclosure
```markdown
## Data Retention Policy

Your prompts are stored for the following durations based on your plan:

- **Free:** 30 days
- **Pro:** 180 days (6 months)
- **Business:** 365 days (1 year)
- **Enterprise:** Configurable (default 730 days)

After this period, prompts are automatically deleted. You can delete your data at any time via Settings > Privacy > Delete My Data.

Enterprise customers: Contact your account manager to customize retention periods for compliance requirements.
```

### Email Notifications (Optional)
```python
# 7 days before deletion
send_email(
    to=user.email,
    subject="Your prompts will be deleted in 7 days",
    body=f"""
    Hello {user.name},
    
    As part of our data retention policy, prompts older than {policy.retention_days} days will be deleted.
    
    The following prompts will be deleted on {deletion_date}:
    - {prompt_count} prompts from {oldest_date} to {cutoff_date}
    
    To preserve these prompts:
    1. Upgrade to a higher plan with longer retention
    2. Export your prompts via Settings > Export Data
    
    This is an automated notification. No action is required if you're comfortable with the deletion.
    """
)
```

---

## Storage Impact Analysis

### Before Implementation
```sql
-- Total prompts stored indefinitely
SELECT 
  COUNT(*) as total_prompts,
  pg_size_pretty(pg_total_relation_size('prompt_analyses')) as storage_size,
  MIN(created_at) as oldest_prompt,
  MAX(created_at) as newest_prompt
FROM prompt_analyses;

-- Result (example):
-- total_prompts: 1,234,567
-- storage_size: 42 GB
-- oldest_prompt: 2023-01-01
-- newest_prompt: 2026-07-12
```

### After Implementation (Projected)
```sql
-- Prompts within retention period
SELECT 
  u.plan_code,
  COUNT(*) as active_prompts,
  pg_size_pretty(SUM(pg_column_size(pa.*))) as storage_size
FROM prompt_analyses pa
JOIN (
  SELECT DISTINCT ON (user_id) user_id, plan_code
  FROM subscriptions
  WHERE active = true
) u ON pa.user_id = u.user_id
WHERE pa.created_at > NOW() - INTERVAL '730 days'  -- Max retention
GROUP BY u.plan_code;

-- Projected reduction:
-- Free tier (30 days): -95% storage
-- Pro tier (180 days): -50% storage
-- Enterprise (730 days): -30% storage
-- Overall: ~60% storage reduction
```

### Cost Savings (Annual)
```python
# Assumptions:
storage_per_prompt = 40 KB  # Average size
storage_cost_per_gb_month = 0.10  # USD (PostgreSQL cloud storage)

# Before: 1.2M prompts * 40 KB = 48 GB
# After: 480K prompts * 40 KB = 19.2 GB (60% reduction)

savings_gb = 48 - 19.2  # 28.8 GB
savings_per_month = savings_gb * storage_cost_per_gb_month  # $2.88
savings_per_year = savings_per_month * 12  # $34.56

# At 100K users scale:
# Savings: ~$3,456/year in storage costs alone
```

---

## Testing & Validation

### Test Cases

**1. Retention Policy Resolution:**
```python
def test_retention_policy_resolution():
    # Free tier
    policy = get_retention_policy(free_user_id)
    assert policy.retention_days == 30
    
    # Pro tier
    policy = get_retention_policy(pro_user_id)
    assert policy.retention_days == 180
    
    # Enterprise with override
    policy = get_retention_policy(enterprise_user_id)
    assert policy.retention_days == 1095  # Custom 3 years
```

**2. Legal Hold Prevents Deletion:**
```python
async def test_legal_hold_prevents_deletion():
    # Create old prompt
    analysis = await create_analysis(created_at=now() - timedelta(days=40))
    
    # Place legal hold
    await place_legal_hold(analysis.id)
    
    # Run cleanup
    stats = await cleanup_expired_prompts()
    
    # Verify NOT deleted
    assert await db.get(PromptAnalysis, analysis.id) is not None
    assert stats["skipped_legal_hold"] == 1
```

**3. Cleanup Respects Retention Period:**
```python
async def test_cleanup_respects_retention():
    # Create prompts at various ages
    old_prompt = await create_analysis(created_at=now() - timedelta(days=35))
    recent_prompt = await create_analysis(created_at=now() - timedelta(days=20))
    
    # Free tier: 30 days retention
    stats = await cleanup_expired_prompts()
    
    # Verify old deleted, recent kept
    assert await db.get(PromptAnalysis, old_prompt.id) is None
    assert await db.get(PromptAnalysis, recent_prompt.id) is not None
```

---

## Rollout Plan

### Phase 1: Dry-Run (Week 1)
```bash
# Run worker in dry-run mode
python -m workers.retention_cleanup_worker --dry-run --once

# Analyze what would be deleted
SELECT plan_code, COUNT(*) as would_delete
FROM retention_audit_preview
GROUP BY plan_code;
```

### Phase 2: Soft Launch (Week 2)
- Enable cleanup for **Free tier only** (lowest risk)
- Monitor deletion rates, error rates
- Verify no customer complaints

### Phase 3: Staged Rollout (Weeks 3-4)
- Enable for Starter/Pro tiers
- Enable for Business/Team tiers
- Enable for Enterprise (with individual approval)

### Phase 4: Full Production (Week 5)
- Deploy as Kubernetes CronJob
- Enable monitoring/alerting
- Document runbook for support team

---

## Support Runbook

### Common Issues

**Issue: User wants to recover deleted prompts**
```
Resolution:
1. Check retention_audit table for deletion timestamp
2. If deleted < 7 days ago, attempt restore from database backup
3. If deleted > 7 days ago, inform user data is permanently deleted per retention policy
4. Offer prompt export feature for future prevention
```

**Issue: Enterprise customer needs longer retention**
```
Resolution:
1. Verify customer is on Enterprise plan
2. Update organization.retention_override_days:
   UPDATE organizations SET retention_override_days = 1095 WHERE id = ?;
3. Confirm change via API: GET /organizations/{org_id}/retention
4. Document in customer's account notes
```

**Issue: Legal hold needed urgently**
```
Resolution:
1. Verify requester authority (legal team, compliance officer)
2. Place hold:
   INSERT INTO legal_holds (resource_type, resource_id, reason, placed_by)
   VALUES ('prompt_analysis', ?, 'Urgent legal matter', ?);
3. Verify hold is active:
   SELECT * FROM legal_holds WHERE resource_id = ? AND released_at IS NULL;
4. Notify legal team of hold placement
```

---

## Appendix: SQL Queries

### Show Prompts Approaching Deletion
```sql
SELECT 
  pa.id,
  pa.user_id,
  pa.created_at,
  p.code as plan_code,
  CASE 
    WHEN p.code = 'free' THEN 30
    WHEN p.code = 'pro' THEN 180
    WHEN p.code IN ('business', 'team') THEN 365
    WHEN p.code = 'enterprise' THEN COALESCE(o.retention_override_days, 730)
  END as retention_days,
  (NOW() - pa.created_at) as age,
  CASE 
    WHEN p.code = 'free' THEN (NOW() - pa.created_at) - INTERVAL '30 days'
    WHEN p.code = 'pro' THEN (NOW() - pa.created_at) - INTERVAL '180 days'
    WHEN p.code IN ('business', 'team') THEN (NOW() - pa.created_at) - INTERVAL '365 days'
    WHEN p.code = 'enterprise' THEN (NOW() - pa.created_at) - INTERVAL '730 days'
  END as time_until_deletion
FROM prompt_analyses pa
JOIN users u ON pa.user_id = u.id
JOIN subscriptions s ON s.user_id = u.id AND s.active = true
JOIN plans p ON s.plan_id = p.id
LEFT JOIN organizations o ON u.id IN (SELECT user_id FROM organization_members WHERE organization_id = o.id)
WHERE (NOW() - pa.created_at) > INTERVAL '25 days'  -- Within 5 days of Free tier expiration
ORDER BY pa.created_at ASC
LIMIT 100;
```

---

**Report Status:** ✅ Complete  
**Compliance Status:** ✅ GDPR Article 5(1)(e) Compliant  
**Production Readiness:** ✅ Ready for deployment  
**Review Required:** Legal team sign-off on retention periods
