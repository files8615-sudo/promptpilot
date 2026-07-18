# 📊 Monitoring & Alerting Guide

**Project:** Security Hardening  
**Version:** 1.0  
**Date:** July 13, 2026  
**Owner:** SRE Team

---

## Overview

This guide covers monitoring and alerting for the security hardening implementation. It includes metrics to track, dashboards to create, and alerts to configure.

---

## 🎯 Key Metrics to Monitor

### 1. Encryption Metrics

#### Encryption Success Rate
```promql
# Percentage of successfully encrypted prompts
100 * (
  rate(prompt_encryption_success_total[5m])
  /
  rate(prompt_encryption_attempts_total[5m])
)
```

**Target:** >99.9%  
**Alert Threshold:** <99%

#### Encryption Latency
```promql
# p99 encryption latency
histogram_quantile(0.99, 
  rate(prompt_encryption_duration_seconds_bucket[5m])
)
```

**Target:** <1ms (with cached KEK)  
**Alert Threshold:** >5ms

#### Encrypted Prompts Percentage
```sql
-- Query database for percentage of encrypted prompts
SELECT 
  COUNT(*) FILTER (WHERE encryption_version IS NOT NULL) * 100.0 / COUNT(*) as encrypted_pct
FROM prompt_analyses
WHERE created_at > NOW() - INTERVAL '1 hour';
```

**Target:** 100% (for new prompts)  
**Alert Threshold:** <95%

---

### 2. SSRF Protection Metrics

#### SSRF Blocks
```promql
# Rate of SSRF attacks blocked
rate(ssrf_blocks_total[5m])
```

**Normal:** 0-5 per minute  
**Alert Threshold:** >50 per minute (potential attack)

#### SSRF Block Reasons
```promql
# Count by block reason
sum by (reason) (
  rate(ssrf_blocks_total[5m])
)
```

**Track:** metadata_endpoint, private_ip, unapproved_domain

#### False Positives
```promql
# Manual metric: log when legitimate requests are blocked
rate(ssrf_false_positive_total[5m])
```

**Target:** 0  
**Alert Threshold:** >0

---

### 3. Retention Worker Metrics

#### Cleanup Success Rate
```promql
# Percentage of successful cleanup runs
100 * (
  rate(retention_cleanup_success_total[1h])
  /
  rate(retention_cleanup_runs_total[1h])
)
```

**Target:** 100%  
**Alert Threshold:** <95%

#### Prompts Deleted
```promql
# Number of prompts deleted per run
rate(retention_prompts_deleted_total[1h])
```

**Normal:** Varies by retention policy  
**Alert Threshold:** Spike >200% of average

#### Worker Execution Time
```promql
# Time to process batch
histogram_quantile(0.99,
  rate(retention_cleanup_duration_seconds_bucket[1h])
)
```

**Target:** <60 seconds (for 1000 records)  
**Alert Threshold:** >300 seconds

---

### 4. Deletion Orchestrator Metrics

#### Deletion Success Rate
```promql
# Percentage of successful user deletions
100 * (
  rate(user_deletion_success_total[1h])
  /
  rate(user_deletion_attempts_total[1h])
)
```

**Target:** 100% (local only, third-party best effort)  
**Alert Threshold:** <98%

#### Third-Party Deletion Failures
```promql
# Count of third-party deletion failures
sum by (provider) (
  rate(deletion_third_party_failures_total[1h])
)
```

**Track by provider:** stripe, razorpay, sentry  
**Alert Threshold:** >10 per hour

#### Deletion Latency
```promql
# p95 deletion time
histogram_quantile(0.95,
  rate(user_deletion_duration_seconds_bucket[1h])
)
```

**Target:** <30 seconds  
**Alert Threshold:** >120 seconds

---

### 5. Consent Manager Metrics

#### Consent Checks
```promql
# Rate of consent checks
rate(consent_checks_total[5m])
```

**Track:** Should match AI API call rate

#### Consent Denials
```promql
# Rate of denied AI processing requests
rate(consent_denied_total[5m])
```

**Normal:** Low (<1% of checks)  
**Alert Threshold:** Spike >10% of checks

---

### 6. Performance Impact

#### API Latency Change
```promql
# Compare p99 latency before and after
histogram_quantile(0.99, rate(http_request_duration_seconds_bucket[5m]))
```

**Target:** <10% increase  
**Alert Threshold:** >20% increase

#### Database Query Time
```promql
# p95 database query latency
histogram_quantile(0.95, rate(db_query_duration_seconds_bucket[5m]))
```

**Target:** <5% increase  
**Alert Threshold:** >15% increase

#### CPU Usage
```promql
# Average CPU usage
avg(rate(container_cpu_usage_seconds_total[5m]))
```

**Target:** <5% increase  
**Alert Threshold:** >15% increase

---

## 📈 Grafana Dashboards

### Dashboard 1: Security Hardening Overview

**Panels:**

1. **Encryption Status**
   - Encrypted prompts percentage (gauge)
   - Encryption success rate (graph)
   - Encryption latency p99 (graph)

2. **SSRF Protection**
   - SSRF blocks per minute (graph)
   - Block reasons (pie chart)
   - Top blocked IPs/domains (table)

3. **Data Retention**
   - Prompts deleted per hour (graph)
   - Retention worker success rate (gauge)
   - Next scheduled run (stat)

4. **User Deletions**
   - Deletion requests per day (graph)
   - Success rate by provider (table)
   - Average deletion time (gauge)

**JSON Configuration:**
```json
{
  "dashboard": {
    "title": "Security Hardening Overview",
    "tags": ["security", "hardening", "encryption"],
    "timezone": "UTC",
    "panels": [
      {
        "title": "Encrypted Prompts %",
        "type": "gauge",
        "targets": [{
          "expr": "100 * encryption_enabled_prompts / total_prompts"
        }],
        "fieldConfig": {
          "defaults": {
            "thresholds": {
              "steps": [
                {"value": 0, "color": "red"},
                {"value": 95, "color": "yellow"},
                {"value": 99, "color": "green"}
              ]
            }
          }
        }
      }
    ]
  }
}
```

---

### Dashboard 2: Performance Impact

**Panels:**

1. **API Latency Comparison**
   - Before hardening (baseline)
   - After hardening (current)
   - Difference percentage

2. **Resource Usage**
   - CPU usage over time
   - Memory usage over time
   - Database connections

3. **Error Rates**
   - 4xx errors
   - 5xx errors
   - Timeout errors

---

## 🚨 PagerDuty Alerts

### Critical Alerts (P0 - Page immediately)

#### Alert 1: Encryption Failures Spike
```yaml
alert: EncryptionFailuresHigh
expr: |
  (
    rate(prompt_encryption_failures_total[5m]) /
    rate(prompt_encryption_attempts_total[5m])
  ) > 0.01
for: 5m
labels:
  severity: critical
  component: encryption
annotations:
  summary: "High encryption failure rate"
  description: "{{ $value | humanizePercentage }} of encryptions failing"
```

**Action:** Page on-call engineer immediately

#### Alert 2: Database Migration Failed
```yaml
alert: DatabaseMigrationFailed
expr: alembic_migration_failed == 1
for: 1m
labels:
  severity: critical
  component: database
annotations:
  summary: "Database migration failed"
  description: "Alembic migration encountered an error"
```

**Action:** Page database admin and engineering lead

#### Alert 3: SSRF Protection Disabled
```yaml
alert: SSRFProtectionDisabled
expr: ssrf_protection_enabled == 0
for: 1m
labels:
  severity: critical
  component: security
annotations:
  summary: "SSRF protection is disabled"
  description: "Critical security feature not active"
```

**Action:** Page security team immediately

---

### High Priority Alerts (P1 - Notify within 15 minutes)

#### Alert 4: Retention Worker Failing
```yaml
alert: RetentionWorkerFailing
expr: |
  (
    rate(retention_cleanup_failures_total[1h]) /
    rate(retention_cleanup_runs_total[1h])
  ) > 0.1
for: 1h
labels:
  severity: high
  component: retention
annotations:
  summary: "Retention worker failing frequently"
  description: "{{ $value | humanizePercentage }} of runs failing"
```

**Action:** Notify SRE team

#### Alert 5: User Deletion Failures
```yaml
alert: UserDeletionsFailing
expr: |
  rate(user_deletion_failures_total[1h]) > 5
for: 15m
labels:
  severity: high
  component: gdpr
annotations:
  summary: "Multiple user deletion failures"
  description: "{{ $value }} deletions failed in the last hour"
```

**Action:** Notify engineering team

---

### Medium Priority Alerts (P2 - Review during business hours)

#### Alert 6: Encrypted Percentage Low
```yaml
alert: EncryptedPromptsLow
expr: |
  (
    encrypted_prompts_count /
    total_prompts_count
  ) < 0.95
for: 1h
labels:
  severity: medium
  component: encryption
annotations:
  summary: "Less than 95% of prompts encrypted"
  description: "Only {{ $value | humanizePercentage }} encrypted"
```

**Action:** Review during business hours

#### Alert 7: SSRF Blocks Spike
```yaml
alert: SSRFBlocksSpike
expr: |
  rate(ssrf_blocks_total[5m]) > 50
for: 10m
labels:
  severity: medium
  component: security
annotations:
  summary: "High rate of SSRF blocks"
  description: "{{ $value }} blocks per second - possible attack"
```

**Action:** Review logs, notify security team

---

## 📊 Logging Configuration

### Log Levels by Component

```yaml
logging:
  version: 1
  formatters:
    json:
      format: '{"time":"%(asctime)s","level":"%(levelname)s","msg":"%(message)s"}'
  
  loggers:
    services.encryption:
      level: INFO  # Don't log DEBUG (may leak plaintext)
      handlers: [json]
    
    services.security.ssrf_protection:
      level: INFO  # Log all blocks
      handlers: [json, security_file]
    
    services.gdpr.deletion_orchestrator:
      level: INFO  # Audit trail
      handlers: [json, audit_file]
    
    workers.retention_cleanup:
      level: INFO
      handlers: [json]
```

### Important: Never Log Decrypted Data

```python
# BAD - Don't do this
logger.info(f"Decrypted prompt: {decrypted_text}")

# GOOD - Log metadata only
logger.info(
    "Prompt decrypted successfully",
    extra={
        "analysis_id": analysis.id,
        "user_id": str(user_id)[:8],  # Truncated
        "encryption_version": analysis.encryption_version
    }
)
```

---

## 🔍 Log Queries

### Find Encryption Failures
```
level:ERROR AND component:encryption AND message:*failed*
| stats count by error_type
```

### Find SSRF Blocks
```
component:ssrf_protection AND action:blocked
| stats count by block_reason, blocked_url_domain
```

### Find Deletion Failures
```
component:deletion_orchestrator AND status:failed
| stats count by provider, failure_reason
```

---

## 📞 Runbooks

### Runbook 1: High Encryption Failure Rate

**Symptoms:** >1% of encryptions failing

**Investigation:**
1. Check Vault status: `vault status`
2. Check KEK availability
3. Check database connectivity
4. Review error logs for specific failures

**Resolution:**
1. If Vault down: Restart Vault service
2. If key issue: Rotate to backup key
3. If database: Check connection pool

---

### Runbook 2: SSRF Protection Blocking Legitimate Requests

**Symptoms:** Customer reports API failures, SSRF blocks in logs

**Investigation:**
1. Check blocked URL: Is it a new legitimate provider?
2. Review `ssrf_blocks_total` metric by domain
3. Check if domain in APPROVED_DOMAINS list

**Resolution:**
1. Add domain to allowlist in `services/security/ssrf_protection.py`
2. Deploy hotfix
3. Notify customer

---

### Runbook 3: Retention Worker Stuck

**Symptoms:** Worker not completing, high CPU

**Investigation:**
1. Check worker logs: `kubectl logs job/retention-cleanup-xxx`
2. Check if legal hold blocking deletion
3. Check database load

**Resolution:**
1. If hung: Kill job and restart
2. If legal hold: Review holds, extend expiration
3. If database overload: Reduce batch size

---

## ✅ Dashboard Setup Instructions

### Step 1: Import Grafana Dashboard
```bash
# Create dashboard from JSON
curl -X POST http://grafana:3000/api/dashboards/db \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $GRAFANA_API_KEY" \
  -d @k8s/monitoring/dashboards/security-hardening.json
```

### Step 2: Configure Prometheus Scraping
```yaml
# prometheus.yml
scrape_configs:
  - job_name: 'prompt-api'
    kubernetes_sd_configs:
      - role: pod
        namespaces:
          names: ['production']
    relabel_configs:
      - source_labels: [__meta_kubernetes_pod_label_app]
        action: keep
        regex: prompt-api
```

### Step 3: Configure PagerDuty Integration
```bash
# Add PagerDuty integration key to Alertmanager
kubectl create secret generic alertmanager-config \
  --from-literal=pagerduty-key=$PAGERDUTY_KEY \
  -n monitoring
```

---

**Document Version:** 1.0  
**Last Updated:** July 13, 2026  
**Owner:** SRE Team  
**Next Review:** After production deployment
