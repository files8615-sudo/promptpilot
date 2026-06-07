# Production Deployment Strategy

## Zero-Downtime Rolling Deployment

### Prerequisites
- Kubernetes 1.20+ with rolling update strategy configured
- PodDisruptionBudgets enforced (minAvailable ≥ 2)
- Health checks configured (startup, liveness, readiness)
- Graceful shutdown handlers (preStop hooks)

### Deployment Process

#### Phase 1: Pre-Deployment Validation
```bash
# Verify cluster health
kubectl get nodes -o wide
kubectl get pvc -n universal-ai

# Verify current replicas
kubectl get deployments -n universal-ai
kubectl get statefulsets -n universal-ai

# Capture current state for rollback
kubectl get all -n universal-ai -o yaml > backup-state.yaml
```

#### Phase 2: Update Image
```bash
# Build new image
docker build -t universal-ai:VERSION .
docker push registry.example.com/universal-ai:VERSION

# Update deployment with new image
kubectl set image deployment/api app=universal-ai:VERSION -n universal-ai
kubectl set image deployment/billing-worker app=universal-ai:VERSION -n universal-ai
kubectl set image deployment/websocket-gateway app=universal-ai:VERSION -n universal-ai
```

#### Phase 3: Monitor Rollout
```bash
# Watch rollout progress
kubectl rollout status deployment/api -n universal-ai
kubectl rollout status deployment/billing-worker -n universal-ai
kubectl rollout status deployment/websocket-gateway -n universal-ai

# Monitor pod events
kubectl get events -n universal-ai -w

# Check metrics
kubectl top pods -n universal-ai
```

#### Phase 4: Health Verification
```bash
# Verify all pods are ready
kubectl get pods -n universal-ai -o wide

# Test API endpoints
curl -f https://api.universal-ai.com/health/ready
curl -f https://api.universal-ai.com/health/live

# Verify metrics endpoint
curl -f https://api.universal-ai.com/metrics
```

#### Phase 5: Rollback (if needed)
```bash
# Immediate rollback
kubectl rollout undo deployment/api -n universal-ai
kubectl rollout undo deployment/billing-worker -n universal-ai
kubectl rollout undo deployment/websocket-gateway -n universal-ai

# Verify rollback
kubectl rollout status deployment/api -n universal-ai
```

### Configuration Details

#### Deployment Strategy (Rolling Update)
```yaml
strategy:
  type: RollingUpdate
  rollingUpdate:
    maxSurge: 1           # 1 extra pod during update
    maxUnavailable: 0     # 0 pods unavailable (strict HA)
```

#### Pod Disruption Budgets
- **api**: minAvailable=2 (out of 3 replicas)
- **billing-worker**: minAvailable=2 (out of 3 replicas)
- **websocket-gateway**: minAvailable=1 (out of 2 replicas, implicit in deployment)

#### Health Check Sequence
1. **Startup Probe** (0s delay, 2s period, 30 failures max)
   - Waits for application initialization
   - Prevents liveness/readiness checks before app is ready
   
2. **Readiness Probe** (10s delay, 5s period)
   - Checks `/health/ready` endpoint
   - Returns 200 when pod can accept traffic
   - Failure removes pod from service load balancing
   
3. **Liveness Probe** (30s delay, 10s period)
   - Checks `/health/live` endpoint
   - Failure triggers pod restart
   - Restart count incremented on failure

#### Graceful Shutdown (preStop Hook)
```yaml
lifecycle:
  preStop:
    exec:
      command: ["sleep", "15"]
```
- Sleep 15 seconds allows:
  - kube-proxy to remove pod from iptables rules (~1s)
  - In-flight requests to complete (~10-14s buffer)
  - Drain open connections before SIGTERM

#### Resource Scaling (HPA)
- **Target CPU**: 70% of request (500m → 350m threshold)
- **Target Memory**: 80% of request (512Mi → 410Mi threshold)
- **Scale Up**: 100% increase per minute
- **Scale Down**: 50% decrease, minimum 5 minute wait
- **Replica Range**: 3-20 pods

### Monitoring During Deployment

#### Critical Metrics to Watch
```promql
# Error rate (should be < 0.1%)
rate(http_requests_total{status=~"5.."}[5m])

# Request latency p99 (should be < 500ms)
histogram_quantile(0.99, http_request_duration_seconds_bucket)

# Pod restart count (should be 0)
kube_pod_container_status_restarts_total

# Outbox backlog (should be < 100)
billing_outbox_pending_count

# Database connections (should be < 380)
pg_stat_activity_count
```

#### Alert Conditions
- **Page if** error rate > 1% for 5m
- **Page if** latency p99 > 1000ms for 10m
- **Page if** pod restart count increases during rollout
- **Page if** outbox backlog > 1000 during deployment

### Database Migrations (if needed)

#### Backward-Compatible Migration Steps
1. Add new columns/tables in migration (non-breaking)
2. Deploy code that handles both old and new schema
3. Run migration during low-traffic window
4. Monitor for errors (0 errors for 5 minutes = success)
5. Deploy code that only uses new schema

#### Lock Timeout Settings
```sql
-- Prevent long-running migrations from blocking
SET lock_timeout = '5min';
SET statement_timeout = '30min';

-- Check for blocking queries
SELECT * FROM pg_stat_activity WHERE state = 'active' AND query_duration > 300;
```

### Incident Playbook

#### If Deployment Hangs
```bash
# Check pod logs for startup errors
kubectl logs -n universal-ai deployment/api -f

# Check resource availability
kubectl describe nodes
kubectl describe pvc -n universal-ai

# Force delete stuck pod (last resort)
kubectl delete pod <pod-name> -n universal-ai --force --grace-period=0
```

#### If Rollout Causes Errors
```bash
# Immediate rollback
kubectl rollout undo deployment/api -n universal-ai

# Wait for rollback to complete
kubectl rollout status deployment/api -n universal-ai

# Investigate error cause
kubectl logs -n universal-ai deployment/api --previous
```

#### If Database Connection Pool Exhausted
```bash
# Check connection count
psql -h postgres-primary -U postgres -d universal_ai -c "SELECT count(*) FROM pg_stat_activity;"

# Increase pgbouncer pool size (temporary)
kubectl set env statefulset/postgres -n universal-ai MAX_CONNECTIONS=500

# Restart pgbouncer to pick up new config
kubectl rollout restart deployment/pgbouncer -n universal-ai
```

### Success Criteria
- ✅ All pods in Running state
- ✅ All pods pass readiness probe
- ✅ Error rate < 0.1% for 5 minutes
- ✅ No alerts triggered during rollout
- ✅ Deployment completes in < 10 minutes
- ✅ No customer impact observed

### Post-Deployment Checks
```bash
# Verify new version is running
kubectl get deployments -n universal-ai -o wide

# Check resource usage
kubectl top pods -n universal-ai

# Verify all services are operational
curl -f https://api.universal-ai.com/health/ready
curl -f https://ws.universal-ai.com/health

# Check recent logs for errors
kubectl logs -n universal-ai deployment/api --tail=100 | grep -i error
```

### Helm Deployment (Alternative)

```bash
# Dry-run deployment
helm upgrade --install universal-ai ./deploy/helm \
  --namespace universal-ai \
  --values deploy/helm/values.yaml \
  --dry-run --debug

# Actual deployment
helm upgrade --install universal-ai ./deploy/helm \
  --namespace universal-ai \
  --values deploy/helm/values.yaml \
  --wait --timeout 10m

# Verify deployment
helm get values universal-ai -n universal-ai
helm history universal-ai -n universal-ai

# Rollback if needed
helm rollback universal-ai 1 -n universal-ai
```

### Maintenance Windows
- Prefer low-traffic hours (2-4 AM UTC)
- Maintenance window: 30-60 minutes max
- Always have rollback plan ready
- Have incident commander on-call
- Post deployment notification to status page
