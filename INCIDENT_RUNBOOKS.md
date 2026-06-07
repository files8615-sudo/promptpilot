# Production Incident Runbooks

## Table of Contents
1. [Database Outage](#database-outage)
2. [API Service Degradation](#api-service-degradation)
3. [High Error Rate](#high-error-rate)
4. [Cost Spike](#cost-spike)
5. [Regional Failover](#regional-failover)
6. [Provider API Failure](#provider-api-failure)
7. [Memory Exhaustion](#memory-exhaustion)
8. [Security Incident](#security-incident)

---

## Database Outage

**Severity:** CRITICAL  
**Impact:** All operations blocked  
**Response Time:** < 5 minutes

### Initial Triage (0-2 minutes)

1. **Page On-Call Database Engineer immediately**
   ```bash
   # Verify database is actually down
   kubectl exec -n universal-ai postgres-0 -- pg_isready
   # Expected: "accepting connections" if up
   ```

2. **Check Prometheus alerts**
   ```bash
   # Open Prometheus: https://prometheus.universal-ai.com
   # Look for: pg_stat_activity_count, pg_replication_lag
   ```

3. **Check pod status**
   ```bash
   kubectl get pods -n universal-ai | grep postgres
   # Check if pods are Running/Ready
   ```

### Recovery (2-5 minutes)

**If PostgreSQL process died:**
```bash
# Check pod logs
kubectl logs -n universal-ai postgres-0

# Restart pod
kubectl delete pod postgres-0 -n universal-ai

# Wait for StatefulSet to recreate it
kubectl rollout status statefulset/postgres -n universal-ai
```

**If replication is broken:**
```bash
# Check replication status
kubectl exec -n universal-ai postgres-0 -- psql -U postgres -c \
  "SELECT client_addr, state, sync_state FROM pg_stat_replication;"

# If replica is lagged, resync from base backup
kubectl exec -n universal-ai postgres-1 -- pg_basebackup -h postgres-0 -D /var/lib/postgresql/data
```

**If disk is full:**
```bash
# Check disk usage
kubectl exec -n universal-ai postgres-0 -- df -h /var/lib/postgresql/data

# If > 90%, request emergency storage increase
# Failing that, trigger pgvacuum FULL (this will lock tables)
kubectl exec -n universal-ai postgres-0 -- psql -U postgres -d universal_ai -c \
  "VACUUM FULL ANALYZE;" # 2-5 minute lock, do during low traffic
```

### Verification (5+ minutes)

```bash
# 1. Verify database is accepting connections
kubectl exec -n universal-ai postgres-0 -- pg_isready

# 2. Check replication lag
kubectl exec -n universal-ai postgres-0 -- psql -U postgres -c \
  "SELECT max(extract(epoch FROM now() - pg_last_wal_receive_lsn())) as lag_sec;"

# 3. Monitor metrics for stabilization
# Watch: pg_stat_activity_count, connection count on Grafana

# 4. Check application logs for recovery
kubectl logs -n universal-ai deployment/api -f | grep -i "database connected"
```

### Post-Incident

1. **Update status page** - "Database service restored"
2. **Collect logs** - `kubectl logs postgres-0 > /tmp/postgres-incident.log`
3. **Review** - Why did it fail? Disk space? Memory? Connection leak?
4. **Prevent recurrence** - Add monitoring, adjust limits, upgrade capacity

---

## API Service Degradation

**Severity:** HIGH  
**Impact:** Slow requests, timeouts, higher latency  
**Response Time:** < 3 minutes

### Initial Triage

```bash
# 1. Check error rate
kubectl logs -n universal-ai deployment/api -f | grep ERROR | wc -l

# 2. Check latency (Prometheus)
histogram_quantile(0.99, http_request_duration_seconds_bucket)

# 3. Check pod resources
kubectl top pods -n universal-ai | grep api

# 4. Check HPA status
kubectl get hpa -n universal-ai
```

### Common Causes & Fixes

**High CPU/Memory usage:**
```bash
# Scale up
kubectl patch hpa api -n universal-ai -p '{"spec":{"minReplicas":5}}'

# Check for memory leaks
kubectl top pods -n universal-ai -l app=api --sort-by=memory
```

**Slow database queries:**
```bash
# Identify slow queries
kubectl exec -n universal-ai postgres-0 -- psql -U postgres -d universal_ai -c \
  "SELECT query, mean_time FROM pg_stat_statements ORDER BY mean_time DESC LIMIT 10;"

# Kill long-running transaction
kubectl exec -n universal-ai postgres-0 -- psql -U postgres -c \
  "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE duration > 300000;"
```

**Stuck requests / deadlocks:**
```bash
# Find blocking queries
kubectl exec -n universal-ai postgres-0 -- psql -U postgres -c \
  "SELECT pid, usename, pg_blocking_pids(pid) FROM pg_stat_activity WHERE pg_blocking_pids(pid)::text != '{}';"

# Kill blocking transaction
kubectl exec -n universal-ai postgres-0 -- psql -U postgres -c \
  "SELECT pg_terminate_backend(16843);"  # Replace with PID
```

### Verification

```bash
# Monitor latency recovery
kubectl logs deployment/api -f | grep "duration_ms" | tail -100 | awk '{sum+=$NF} END {print "Avg latency:", sum/NR}'

# Confirm error rate dropping
# Watch Prometheus: rate(http_requests_total{status=~"5.."}[5m])
```

---

## High Error Rate

**Severity:** CRITICAL  
**Response Time:** < 2 minutes  
**Threshold:** > 1% error rate for 5 minutes

### Immediate Action

```bash
# 1. Check which endpoints are failing
kubectl logs deployment/api -f | grep "500\|503\|502" | head -20

# 2. Check application logs for stack traces
kubectl logs deployment/api --tail=100 | grep -A 5 "Exception\|Error"

# 3. Check provider status
# Are external APIs (OpenAI, Anthropic, etc) having issues?
curl -f https://status.openai.com || echo "OpenAI status unknown"
```

### Recovery Steps

**If specific endpoint failing:**
```bash
# Get all pods to check if all are failing same endpoint
for POD in $(kubectl get pods -l app=api -o jsonpath='{.items[*].metadata.name}'); do
  echo "=== $POD ==="
  kubectl logs $POD --tail=5 | grep ERROR
done
```

**If application code issue:**
```bash
# Check recent deployments
kubectl rollout history deployment/api -n universal-ai

# Rollback if needed
kubectl rollout undo deployment/api -n universal-ai
kubectl rollout status deployment/api -n universal-ai
```

**If dependent service failing (Redis, Database):**
- See relevant runbook above (Database Outage, Redis OutageNotify)

---

## Cost Spike

**Severity:** MEDIUM  
**Response Time:** < 30 minutes  
**Threshold:** Daily cost increase > 50%

### Initial Analysis

```bash
# 1. Check cost by provider (last 24 hours)
curl -s https://api.universal-ai.com/api/admin/costs/breakdown?days=1 | jq

# 2. Check token usage by organization
curl -s https://api.universal-ai.com/api/admin/costs/by-org?days=1 | jq

# 3. Identify unusual patterns
# Did a new customer onboard?
# Did a job spin up high-volume requests?
```

### Action Plan

**If legitimate high usage:**
```bash
# Contact customer
EMAIL=$(curl -s https://api.universal-ai.com/api/admin/organizations/$ORG_ID | jq -r '.admin_email')

cat << EOF | mail $EMAIL
Subject: Unusual Usage Alert

We've detected elevated API usage on your account today:
- Tokens: $TOKENS
- Cost: ₹$COST
- Provider: $PROVIDER

If this is unexpected, please contact us immediately.
EOF
```

**If runaway job / bug:**
```bash
# Identify source
curl -s https://api.universal-ai.com/api/admin/usage/by-user?hours=1 | jq

# Suspend user/org if necessary
curl -X POST https://api.universal-ai.com/api/admin/organizations/$ORG_ID/suspend \
  -d '{"reason":"Cost spike investigation"}'

# Alert ops team
# Post to Slack: @here Cost spike detected, investigation underway
```

---

## Regional Failover

**Severity:** CRITICAL  
**Impact:** All users in primary region experience ~2min outage  
**Recovery Time:** 2-5 minutes

### Automatic Failover (Controller does this)

The regional failover controller monitors all regions every 60 seconds.  
When primary region fails health checks 3 times (3 min), it automatically:

1. Promotes secondary region to primary
2. Updates global DNS
3. Notifies ops team

### Manual Verification

```bash
# Check current primary
kubectl -n universal-ai get cm multi-region-config -o jsonpath='{.data.regions}' | jq '.primary'

# Verify health of all regions
for REGION in us-east-1 us-west-2 eu-west-1; do
  echo "=== $REGION ==="
  curl -f https://api-$REGION.universal-ai.com/health/ready || echo "UNHEALTHY"
done

# Check replication status
kubectl exec -n universal-ai postgres-primary-0 -- psql -U postgres -c \
  "SELECT client_addr, replay_lag FROM pg_stat_replication;"
```

### Manual Failover (if needed)

```bash
# Only if automatic failover fails or during planned maintenance

# 1. Promote secondary database
kubectl exec -n universal-ai postgres-secondary-0 -- \
  psql -U postgres -c "SELECT pg_promote();"

# 2. Update DNS
# Edit Route53 / Cloud DNS to point api.universal-ai.com to us-west-2

# 3. Verify failover complete
curl -f https://api.universal-ai.com/health/ready
```

### Fallback to Primary

After primary region recovers:

```bash
# Wait 10 minutes for primary to stabilize
# Then during low-traffic window:

# 1. Promote primary back
kubectl exec -n universal-ai postgres-primary-0 -- \
  psql -U postgres -c "SELECT pg_wal_replay_resume();"

# 2. Update DNS back to primary
# Edit Route53 to point to us-east-1

# 3. Monitor for any divergence in secondaries
```

---

## Provider API Failure

**Severity:** HIGH  
**Impact:** Requests to that provider fail  
**Recovery:** Automatic routing to fallback provider

### Detection

```bash
# Check provider status
curl -s https://api.universal-ai.com/api/admin/routing/provider-status | jq

# Provider marked degraded if:
# - success_rate < 95%
# - p99_latency > 10 seconds
# - connection errors increasing
```

### During Outage

The system automatically:
1. Routes new requests to fallback provider
2. Logs all routing decisions for audit
3. Sends alert to ops

### Manual Intervention (if needed)

```bash
# Temporarily disable provider
curl -X POST https://api.universal-ai.com/api/admin/providers/openai/disable \
  -d '{"reason":"API returning 500 errors"}'

# Fallback to alternative
# Routing system will use second-choice provider

# Monitor cost impact
curl -s https://api.universal-ai.com/api/admin/costs/fallback-cost-impact?hours=1
```

### After Recovery

```bash
# Re-enable provider
curl -X POST https://api.universal-ai.com/api/admin/providers/openai/enable

# Monitor for 10 minutes
# Check: success_rate returning to > 99%, latency normalizing
```

---

## Memory Exhaustion

**Severity:** HIGH  
**Response Time:** < 5 minutes  
**Threshold:** Container memory > 85%

### Immediate Triage

```bash
# Which pod is using memory?
kubectl top pods -n universal-ai --sort-by=memory | head -5

# Get detailed info
kubectl describe pod <POD_NAME> -n universal-ai

# Check for OOMKilled events
kubectl get events -n universal-ai | grep OOMKilled
```

### For API Pods

```bash
# Scale up to spread load
kubectl scale deployment api --replicas=10 -n universal-ai

# This triggers HPA to distribute load across more pods
# Each pod uses less memory

# Monitor memory after scaling
kubectl top pods -n universal-ai -l app=api --sort-by=memory
```

### For Database

```bash
# Check what's consuming memory
kubectl exec -n universal-ai postgres-0 -- psql -U postgres -c \
  "SELECT datname, pg_size_pretty(pg_database_size(datname)) FROM pg_database ORDER BY pg_database_size DESC;"

# Clear cache (non-destructive)
kubectl exec -n universal-ai postgres-0 -- psql -U postgres -c \
  "DISCARD PLANS;"

# If still high, may need to increase pod memory limits
kubectl set resources deployment api -n universal-ai --limits=memory=3Gi
```

---

## Security Incident

**Severity:** CRITICAL  
**Response Time:** < 5 minutes  
**Communication:** Alert Security Team + Ops immediately

### Potential Scenarios

1. **Unauthorized API access detected**
2. **Suspicious login patterns** (brute force, etc)
3. **Data exfiltration attempt**
4. **Malicious code injection**

### Immediate Actions (within 60 seconds)

```bash
# 1. Revoke compromised API keys
curl -X POST https://api.universal-ai.com/api/admin/keys/revoke-all

# 2. Block suspicious IPs
kubectl exec -n universal-ai postgres-0 -- \
  psql -U postgres -c "INSERT INTO ip_blocklist VALUES ('192.0.2.1');"

# 3. Isolate affected resources
kubectl cordon node $NODE  # Prevent new pods on that node

# 4. Collect evidence
kubectl logs deployment/api --tail=1000 > /tmp/incident-logs.txt
docker cp postgres-0:/var/log/postgresql/postgresql.log /tmp/postgres-audit.log
```

### Investigation (1-2 hours)

```bash
# 1. Check audit logs for unusual activity
curl -s https://api.universal-ai.com/api/admin/audit/logs?days=1 | jq '.logs | map(select(.admin_email=="unknown"))'

# 2. Review failed auth attempts
curl -s https://api.universal-ai.com/api/admin/audit/failed-auth?hours=2

# 3. Export sensitive data access logs
curl -s https://api.universal-ai.com/api/admin/audit/data-access?hours=24 > /tmp/data-access.json
```

### Notification

1. **Slack:** Post to #security-incidents with severity
2. **Email:** Notify security@universal-ai.com
3. **External:** Prepare customer notification (if data exposed)

### Post-Incident

1. **Forensics report** - Document timeline and findings
2. **Root cause analysis** - How did this happen?
3. **Remediation** - Patch, update policies, monitoring
4. **Post-mortem** - Team discussion within 48 hours

---

## Quick Reference

| Incident | Detection | Page | Recovery Time |
|----------|-----------|------|---|
| DB Down | pg_isready fails | DB Eng | 5 min |
| API Slow | Latency p99 > 500ms | Ops Eng | 3 min |
| High Errors | Error rate > 1% | API Eng | 2 min |
| Cost Spike | Daily cost +50% | Ops Eng | 30 min |
| Failover | Region health fails 3× | Auto | 5 min |
| Provider Fail | Success rate < 95% | Auto | Immediate |
| Memory High | Container > 85% | Ops Eng | 5 min |
| Security | Login anomaly | Security | <60 sec |

---

## Escalation Matrix

```
Severity | Page | Escalation Path | SLA
---------|------|-----------------|-----
P1 (Critical) | Immediately | VP Eng → CEO | 15 min response
P2 (High) | Within 5 min | Team Lead → VP | 1 hour response
P3 (Medium) | Within 15 min | Individual IC | 4 hour response
P4 (Low) | Next business day | Team | 1 week response
```

---

## Always Remember

1. **Communicate early** - Update status page in first minute
2. **Prioritize stability** - Fix > explain, explain can come later
3. **Document everything** - Every action logged for post-mortem
4. **Escalate when stuck** - Don't spend 5+ min without escalating
5. **Follow playbook** - These runbooks save time, use them
