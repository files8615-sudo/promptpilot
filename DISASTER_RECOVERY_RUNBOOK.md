# Disaster Recovery Runbook

**Version:** 1.0  
**Last Updated:** 2026-07-12  
**Owner:** SRE Team  
**Review Cycle:** Quarterly

---

## Executive Summary

This runbook provides step-by-step procedures for recovering critical infrastructure components in the event of a catastrophic failure. All procedures have been tested in staging environments.

### Recovery Time Objectives (RTO)

| Component | RTO | RPO | Priority |
|-----------|-----|-----|----------|
| PostgreSQL Database | 1 hour | 15 minutes | P0 |
| Redis Cache/Queue | 30 minutes | 5 minutes | P0 |
| HashiCorp Vault | 2 hours | 0 (no data loss) | P1 |
| Kubernetes Cluster | 4 hours | N/A | P1 |
| Application Services | 30 minutes | N/A | P2 |

---

## 1. PostgreSQL Database Recovery

### 1.1 Backup Strategy

**Automated Backups:**
- **Full Backup:** Daily at 02:00 UTC
- **WAL Archiving:** Continuous (15-minute segments)
- **Retention:** 30 days
- **Storage:** AWS S3 (encrypted with KMS)

**Backup Location:**
```
s3://promptintel-backups-prod/postgres/
├── full/
│   ├── 2026-07-12_02-00-00.sql.gz
│   ├── 2026-07-11_02-00-00.sql.gz
│   └── ...
└── wal/
    ├── 000000010000000000000001
    ├── 000000010000000000000002
    └── ...
```

### 1.2 Recovery Procedures

#### Scenario A: Database Corruption (Data Intact)

**Symptoms:**
- PostgreSQL won't start
- Error: "invalid page header"
- Checksum failures

**Recovery Steps:**

1. **Stop Application Traffic:**
```bash
kubectl scale deployment prompt-api --replicas=0
```

2. **Identify Last Good Backup:**
```bash
aws s3 ls s3://promptintel-backups-prod/postgres/full/ --recursive | tail -n 7
```

3. **Restore from Backup:**
```bash
# Download latest backup
aws s3 cp s3://promptintel-backups-prod/postgres/full/2026-07-12_02-00-00.sql.gz .

# Stop PostgreSQL
sudo systemctl stop postgresql

# Clear data directory
sudo rm -rf /var/lib/postgresql/14/main/*

# Restore backup
gunzip 2026-07-12_02-00-00.sql.gz
sudo -u postgres psql < 2026-07-12_02-00-00.sql

# Start PostgreSQL
sudo systemctl start postgresql
```

4. **Verify Database:**
```bash
psql $DATABASE_URL -c "SELECT COUNT(*) FROM users;"
psql $DATABASE_URL -c "SELECT COUNT(*) FROM prompt_analyses;"
```

5. **Resume Application:**
```bash
kubectl scale deployment prompt-api --replicas=3
```

**RTO:** 1 hour  
**RPO:** 15 minutes (time since last WAL segment)

---

#### Scenario B: Complete Data Loss

**Symptoms:**
- Disk failure
- Database deleted
- No running instance

**Recovery Steps:**

1. **Provision New Database Instance:**
```bash
# Terraform (if infrastructure destroyed)
cd terraform/environments/prod
terraform apply -target=module.postgres

# Or manually via cloud console
```

2. **Restore Latest Full Backup:**
```bash
# Download backup
aws s3 cp s3://promptintel-backups-prod/postgres/full/2026-07-12_02-00-00.sql.gz .

# Restore
gunzip 2026-07-12_02-00-00.sql.gz
psql $NEW_DATABASE_URL < 2026-07-12_02-00-00.sql
```

3. **Apply WAL Archives (Point-in-Time Recovery):**
```bash
# Download WAL segments since backup
aws s3 sync s3://promptintel-backups-prod/postgres/wal/ /var/lib/postgresql/14/main/pg_wal/

# Configure recovery
cat > /var/lib/postgresql/14/main/recovery.conf <<EOF
restore_command = 'cp /var/lib/postgresql/14/main/pg_wal/%f %p'
recovery_target_time = '2026-07-12 14:30:00+00'
EOF

# Start PostgreSQL in recovery mode
sudo systemctl start postgresql

# Monitor recovery
tail -f /var/lib/postgresql/14/main/log/postgresql-*.log
```

4. **Promote to Primary:**
```bash
sudo -u postgres pg_ctl promote -D /var/lib/postgresql/14/main
```

5. **Update Connection Strings:**
```bash
# Update Kubernetes secrets
kubectl create secret generic db-credentials \
  --from-literal=url=$NEW_DATABASE_URL \
  --dry-run=client -o yaml | kubectl apply -f -

# Restart pods to pick up new connection
kubectl rollout restart deployment prompt-api
```

6. **Verify Data Integrity:**
```bash
# Check record counts
psql $NEW_DATABASE_URL -c "SELECT 
  (SELECT COUNT(*) FROM users) as users,
  (SELECT COUNT(*) FROM prompt_analyses) as prompts,
  (SELECT COUNT(*) FROM subscriptions) as subscriptions;"

# Verify latest data
psql $NEW_DATABASE_URL -c "SELECT * FROM prompt_analyses ORDER BY created_at DESC LIMIT 5;"
```

**RTO:** 2 hours  
**RPO:** 15 minutes

---

### 1.3 Database Failover (Multi-Region)

**Architecture:**
- **Primary:** us-east-1 (Read/Write)
- **Replica:** us-west-2 (Read-Only)
- **Replication:** Async streaming replication

**Failover Procedure:**

1. **Verify Primary is Down:**
```bash
pg_isready -h primary.db.promptintel.com -p 5432
# Returns: no response
```

2. **Promote Replica to Primary:**
```bash
ssh db-replica-us-west-2

# Promote
sudo -u postgres pg_ctl promote -D /var/lib/postgresql/14/main

# Verify promotion
psql -c "SELECT pg_is_in_recovery();"
# Should return: f (false = primary)
```

3. **Update DNS:**
```bash
# Route53 hosted zone update
aws route53 change-resource-record-sets \
  --hosted-zone-id Z1234567890ABC \
  --change-batch file://failover-dns.json

# failover-dns.json:
{
  "Changes": [{
    "Action": "UPSERT",
    "ResourceRecordSet": {
      "Name": "primary.db.promptintel.com",
      "Type": "CNAME",
      "TTL": 60,
      "ResourceRecords": [{"Value": "db-replica-us-west-2.rds.amazonaws.com"}]
    }
  }]
}
```

4. **Verify Application Connectivity:**
```bash
# Application should reconnect automatically (60-second TTL)
kubectl logs -f deployment/prompt-api | grep "Database connected"
```

**RTO:** 5 minutes  
**RPO:** <1 minute (streaming replication lag)

---

## 2. Redis Recovery

### 2.1 Backup Strategy

**Automated Backups:**
- **RDB Snapshots:** Every 6 hours
- **AOF:** Append-only file (fsync every second)
- **Retention:** 7 days
- **Storage:** AWS S3

**Backup Location:**
```
s3://promptintel-backups-prod/redis/
├── rdb/
│   ├── 2026-07-12_08-00-00.rdb
│   └── ...
└── aof/
    └── appendonly.aof
```

### 2.2 Recovery Procedures

#### Scenario A: Redis Crash (Data Intact)

**Recovery Steps:**

1. **Restart Redis:**
```bash
sudo systemctl restart redis

# Verify
redis-cli ping
# Expected: PONG
```

2. **Check Data Integrity:**
```bash
redis-cli INFO keyspace
# Verify key counts match expected
```

**RTO:** 5 minutes  
**RPO:** 1 second (AOF fsync interval)

---

#### Scenario B: Data Loss

**Recovery Steps:**

1. **Stop Redis:**
```bash
sudo systemctl stop redis
```

2. **Download Latest Backup:**
```bash
aws s3 cp s3://promptintel-backups-prod/redis/rdb/2026-07-12_08-00-00.rdb /var/lib/redis/dump.rdb
aws s3 cp s3://promptintel-backups-prod/redis/aof/appendonly.aof /var/lib/redis/appendonly.aof

sudo chown redis:redis /var/lib/redis/*.{rdb,aof}
```

3. **Start Redis with AOF Recovery:**
```bash
# Enable AOF
redis-cli CONFIG SET appendonly yes

# Start Redis
sudo systemctl start redis

# Monitor recovery
tail -f /var/log/redis/redis-server.log
```

4. **Verify Data:**
```bash
redis-cli KEYS "user:*" | wc -l
redis-cli KEYS "session:*" | wc -l
```

**RTO:** 30 minutes  
**RPO:** 5 minutes (RDB + AOF replay)

---

## 3. HashiCorp Vault Recovery

### 3.1 Backup Strategy

**Vault Data:**
- **Backend:** Raft integrated storage
- **Snapshots:** Daily
- **Unseal Keys:** Stored in AWS Secrets Manager (Shamir's Secret Sharing: 5 keys, threshold 3)
- **Root Token:** Stored in AWS Secrets Manager (break-glass only)

### 3.2 Recovery Procedures

#### Scenario A: Vault Sealed

**Recovery Steps:**

1. **Check Seal Status:**
```bash
vault status
# Output: Sealed: true
```

2. **Retrieve Unseal Keys:**
```bash
# Get unseal keys from AWS Secrets Manager (requires admin IAM role)
aws secretsmanager get-secret-value \
  --secret-id prod/vault/unseal-keys \
  --query SecretString --output text | jq -r '.keys[]'
```

3. **Unseal Vault (requires 3 of 5 keys):**
```bash
vault operator unseal <KEY_1>
vault operator unseal <KEY_2>
vault operator unseal <KEY_3>

# Verify
vault status
# Output: Sealed: false
```

**RTO:** 15 minutes  
**RPO:** 0 (no data loss)

---

#### Scenario B: Complete Vault Cluster Loss

**Recovery Steps:**

1. **Provision New Vault Cluster:**
```bash
cd terraform/environments/prod
terraform apply -target=module.vault
```

2. **Initialize Vault:**
```bash
vault operator init -key-shares=5 -key-threshold=3

# OUTPUT (SAVE IMMEDIATELY):
Unseal Key 1: <KEY_1>
Unseal Key 2: <KEY_2>
Unseal Key 3: <KEY_3>
Unseal Key 4: <KEY_4>
Unseal Key 5: <KEY_5>
Initial Root Token: <ROOT_TOKEN>
```

3. **Store Unseal Keys:**
```bash
# Store in AWS Secrets Manager
aws secretsmanager create-secret \
  --name prod/vault/unseal-keys \
  --secret-string '{"keys":["<KEY_1>","<KEY_2>","<KEY_3>","<KEY_4>","<KEY_5>"]}'

aws secretsmanager create-secret \
  --name prod/vault/root-token \
  --secret-string '{"token":"<ROOT_TOKEN>"}'
```

4. **Unseal Vault:**
```bash
vault operator unseal <KEY_1>
vault operator unseal <KEY_2>
vault operator unseal <KEY_3>
```

5. **Restore Snapshot:**
```bash
# Download latest snapshot
aws s3 cp s3://promptintel-backups-prod/vault/2026-07-12.snap .

# Restore (requires root token)
export VAULT_TOKEN=<ROOT_TOKEN>
vault operator raft snapshot restore 2026-07-12.snap
```

6. **Enable Transit Engine:**
```bash
vault secrets enable transit

# Verify encryption keys
vault list transit/keys/
```

7. **Update Application Vault Config:**
```bash
# Update Kubernetes ConfigMap
kubectl edit configmap vault-config

# Update VAULT_ADDR if changed
VAULT_ADDR: https://vault-new.prod.example.com
```

**RTO:** 2 hours  
**RPO:** 24 hours (daily snapshots)

---

## 4. Kubernetes Cluster Recovery

### 4.1 Backup Strategy

**Cluster State:**
- **etcd Snapshots:** Every 6 hours
- **Manifest Backups:** Git repository (Infrastructure as Code)
- **Persistent Volumes:** Automated snapshots

### 4.2 Recovery Procedures

#### Scenario A: Control Plane Failure

**Recovery Steps:**

1. **Verify Control Plane Status:**
```bash
kubectl get nodes
# ERROR: Unable to connect to the server
```

2. **Restore etcd from Snapshot:**
```bash
# SSH to control plane node
ssh control-plane-1.prod

# Download snapshot
aws s3 cp s3://promptintel-backups-prod/etcd/2026-07-12_08-00-00.db .

# Stop etcd
sudo systemctl stop etcd

# Restore snapshot
sudo ETCDCTL_API=3 etcdctl snapshot restore 2026-07-12_08-00-00.db \
  --data-dir=/var/lib/etcd-restore \
  --name control-plane-1 \
  --initial-cluster control-plane-1=https://10.0.1.10:2380 \
  --initial-advertise-peer-urls https://10.0.1.10:2380

# Replace data directory
sudo rm -rf /var/lib/etcd
sudo mv /var/lib/etcd-restore /var/lib/etcd

# Start etcd
sudo systemctl start etcd
```

3. **Verify Cluster:**
```bash
kubectl get nodes
kubectl get pods --all-namespaces
```

**RTO:** 1 hour  
**RPO:** 6 hours (snapshot interval)

---

#### Scenario B: Complete Cluster Loss

**Recovery Steps:**

1. **Provision New Cluster:**
```bash
# Using Terraform
cd terraform/environments/prod
terraform apply -target=module.eks

# Or using kops/eksctl
eksctl create cluster -f cluster-config.yaml
```

2. **Restore Application Manifests:**
```bash
# Clone infrastructure repository
git clone https://github.com/promptintel/k8s-manifests.git
cd k8s-manifests/prod

# Apply all manifests
kubectl apply -f namespaces/
kubectl apply -f configmaps/
kubectl apply -f secrets/
kubectl apply -f deployments/
kubectl apply -f services/
kubectl apply -f ingress/
```

3. **Restore Persistent Volumes:**
```bash
# List available snapshots
aws ec2 describe-snapshots --owner-ids self --filters "Name=tag:Cluster,Values=prod"

# Create volumes from snapshots
aws ec2 create-volume \
  --snapshot-id snap-1234567890abcdef0 \
  --availability-zone us-east-1a \
  --volume-type gp3 \
  --tags "Key=Cluster,Value=prod"

# Update PersistentVolume manifests with new volume IDs
kubectl apply -f pv-postgres.yaml
kubectl apply -f pv-redis.yaml
```

4. **Verify Application Health:**
```bash
kubectl get pods --all-namespaces
kubectl logs -f deployment/prompt-api
```

**RTO:** 4 hours  
**RPO:** Depends on external data stores (PostgreSQL, Redis)

---

## 5. Cross-Region Failover

### 5.1 Architecture

**Primary Region:** us-east-1  
**DR Region:** us-west-2

**Data Replication:**
- PostgreSQL: Streaming replication (async)
- Redis: Redis Sentinel (async)
- S3: Cross-region replication (CRR)

### 5.2 Failover Procedure

**Trigger Conditions:**
- Primary region unavailable for >15 minutes
- Database replication lag <30 seconds

**Steps:**

1. **Verify Primary Region Down:**
```bash
# Health check
curl https://api.promptpilot.ai/health
# No response or HTTP 503
```

2. **Promote DR Database:**
```bash
# See Section 1.3 (Database Failover)
```

3. **Update DNS (Route53):**
```bash
aws route53 change-resource-record-sets \
  --hosted-zone-id Z1234567890ABC \
  --change-batch file://dr-failover.json

# dr-failover.json:
{
  "Changes": [
    {
      "Action": "UPSERT",
      "ResourceRecordSet": {
        "Name": "api.promptpilot.ai",
        "Type": "A",
        "TTL": 60,
        "ResourceRecords": [{"Value": "54.X.X.X"}]  # DR region LB
      }
    }
  ]
}
```

4. **Scale DR Region:**
```bash
kubectl config use-context dr-us-west-2

# Scale up application
kubectl scale deployment prompt-api --replicas=10
kubectl scale deployment prompt-worker --replicas=5

# Monitor
kubectl get hpa
```

5. **Notify Users:**
```bash
# Post status page update
curl -X POST https://status.promptpilot.ai/api/incidents \
  -H "Authorization: Bearer $STATUS_TOKEN" \
  -d '{
    "name": "Primary Region Failover",
    "status": "investigating",
    "message": "We are currently operating from our DR region. Some features may be temporarily unavailable."
  }'
```

**RTO:** 10 minutes (automated)  
**RPO:** <1 minute (streaming replication)

---

## 6. Verification & Testing

### 6.1 Recovery Verification Checklist

After any recovery procedure:

- [ ] **Database Connectivity:**
  ```bash
  psql $DATABASE_URL -c "SELECT 1"
  ```

- [ ] **Redis Connectivity:**
  ```bash
  redis-cli ping
  ```

- [ ] **Vault Connectivity:**
  ```bash
  vault status
  ```

- [ ] **Application Health:**
  ```bash
  curl https://api.promptpilot.ai/health
  ```

- [ ] **Data Integrity:**
  ```bash
  # Check record counts
  psql $DATABASE_URL -c "SELECT COUNT(*) FROM users;"
  
  # Verify latest transactions
  psql $DATABASE_URL -c "SELECT * FROM prompt_analyses ORDER BY created_at DESC LIMIT 5;"
  ```

- [ ] **Authentication:**
  ```bash
  # Test login
  curl -X POST https://api.promptpilot.ai/auth/login \
    -d '{"email":"test@example.com","password":"test"}'
  ```

- [ ] **AI Inference:**
  ```bash
  # Test prompt optimization
  curl -X POST https://api.promptpilot.ai/v1/optimize \
    -H "Authorization: Bearer $TOKEN" \
    -d '{"raw_prompt":"test"}'
  ```

### 6.2 Disaster Recovery Testing

**Schedule:** Quarterly

**Test Scenarios:**
1. Database restore from backup (staging)
2. Redis failover (staging)
3. Vault unsealing (staging)
4. Cross-region DNS failover (dry-run)

**Test Log Template:**
```
DR Test Date: YYYY-MM-DD
Test Scenario: [Database Restore | Redis Failover | etc.]
Test Environment: [Staging | Production DR Region]

Steps Executed:
1. ...
2. ...

Actual RTO: XX minutes
Target RTO: YY minutes
Delta: +/- ZZ minutes

Issues Encountered:
- ...

Action Items:
- [ ] ...
```

---

## 7. Contacts & Escalation

### On-Call Rotation

**PagerDuty Escalation:**
1. SRE On-Call (Primary)
2. Engineering Lead (30 min escalation)
3. CTO (1 hour escalation)

**Contact Information:**
```
SRE Team:      +1-XXX-XXX-XXXX (PagerDuty)
Engineering:   engineering@promptpilot.ai
Security:      security@promptpilot.ai
```

### Vendor Support

**AWS Support:**
- **Plan:** Enterprise
- **Phone:** +1-XXX-XXX-XXXX
- **Priority:** Critical (15-minute response)

**Supabase Support:**
- **Email:** support@supabase.com
- **SLA:** 4-hour response (Pro plan)

---

## 8. Post-Incident Review

After any disaster recovery event:

1. **Schedule Post-Mortem:**
   - Within 48 hours of resolution
   - Attendees: SRE, Engineering, Product

2. **Document Timeline:**
   - Incident start time
   - Detection time
   - Recovery start time
   - Service restored time

3. **Root Cause Analysis:**
   - What happened?
   - Why did it happen?
   - What was the impact?

4. **Action Items:**
   - Preventive measures
   - Monitoring improvements
   - Runbook updates

5. **Update Runbook:**
   - Document lessons learned
   - Update RTO/RPO estimates
   - Add new recovery procedures

---

**Document Status:** ✅ Complete  
**Next Review:** 2026-10-12  
**Owner:** SRE Team  
**Approver:** CTO
