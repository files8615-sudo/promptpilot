# 🚀 PRODUCTION DEPLOYMENT GUIDE

**PromptPilot Backend - Complete Production Deployment Instructions**

---

## 📋 PRE-DEPLOYMENT CHECKLIST

Before deploying to production, verify all items below:

### ✅ Code Readiness
- [ ] All tests passing (`pytest tests/ -v`)
- [ ] No merge conflicts or uncommitted changes
- [ ] Code reviewed and approved
- [ ] CHANGELOG.md updated with changes
- [ ] Version tagged (e.g., `v1.0.0`)

### ✅ Database Readiness
- [ ] All migrations applied and tested on staging
- [ ] No pending migrations (`alembic current` matches `alembic heads`)
- [ ] Backup strategy confirmed (Supabase auto-backup enabled)
- [ ] Connection pool sized correctly for your tier (Free: 50, Pro: 110)

### ✅ Security Readiness
- [ ] All secrets rotated from dev/staging
- [ ] `.env.local` not in git history
- [ ] Pre-commit hooks installed (`pre-commit install`)
- [ ] Dependency vulnerabilities resolved (`pip-audit`)
- [ ] CORS origins configured for production domain

### ✅ Monitoring Readiness
- [ ] Sentry project created and DSN configured
- [ ] Health check endpoints tested (`/health`, `/health/ready`)
- [ ] Log aggregation configured (if using)
- [ ] Alert rules defined (uptime, error rate, latency)

---

## 🔧 DEPLOYMENT PLATFORMS

Choose your deployment platform:

<details>
<summary><b>Railway (Recommended for MVP)</b></summary>

### Step 1: Install Railway CLI
```bash
npm install -g @railway/cli
railway login
```

### Step 2: Create New Project
```bash
railway init
railway link [project-id]
```

### Step 3: Configure Environment Variables
```bash
# Use the Railway dashboard or CLI
railway variables set DATABASE_URL=postgresql://...
railway variables set REDIS_URL=rediss://...
railway variables set SECRET_KEY=$(python -c "import secrets; print(secrets.token_hex(32))")
railway variables set AEGIS_MASTER_KEY=$(python -c "import secrets; print(secrets.token_hex(32))")
railway variables set GROQ_API_KEY=gsk_...
railway variables set OPENAI_API_KEY=sk-proj-...
railway variables set ANTHROPIC_API_KEY=sk-ant-...
railway variables set STRIPE_SECRET_KEY=sk_live_...
railway variables set RAZORPAY_KEY_ID=rzp_live_...
railway variables set SUPABASE_URL=https://....supabase.co
railway variables set SUPABASE_JWT_SECRET=...
railway variables set SENTRY_DSN=https://...
railway variables set WEB_CONCURRENCY=4
railway variables set ENV=production
```

### Step 4: Deploy
```bash
railway up
```

### Step 5: Verify
```bash
railway logs
# Check health endpoint
curl https://your-app.railway.app/health
```

### Railway Configuration (`railway.toml`)
```toml
[build]
builder = "nixpacks"

[deploy]
startCommand = "uvicorn api:app --host 0.0.0.0 --port $PORT"
healthcheckPath = "/health"
healthcheckTimeout = 30
restartPolicyType = "on_failure"
restartPolicyMaxRetries = 3

[[services]]
name = "backend"
port = 8000
```

</details>

<details>
<summary><b>Render</b></summary>

### Step 1: Create New Web Service
1. Go to https://dashboard.render.com/
2. Click "New +" → "Web Service"
3. Connect your GitHub repository

### Step 2: Configure Service
```yaml
# render.yaml
services:
  - type: web
    name: promptpilot-backend
    env: python
    region: oregon
    plan: starter  # or pro
    branch: main
    buildCommand: "pip install -r requirements.txt"
    startCommand: "uvicorn api:app --host 0.0.0.0 --port $PORT"
    healthCheckPath: /health
    envVars:
      - key: PYTHON_VERSION
        value: 3.11
      - key: WEB_CONCURRENCY
        value: 4
      - key: ENV
        value: production
      # Add all secrets in Render dashboard
```

### Step 3: Set Environment Variables
Use Render dashboard to add all secrets from `.env.production.template`

### Step 4: Deploy
Push to `main` branch triggers automatic deployment

### Step 5: Monitor
Check logs in Render dashboard

</details>

<details>
<summary><b>Google Cloud Run</b></summary>

### Step 1: Build Container
```bash
# Use Cloud Build
gcloud builds submit --tag gcr.io/[PROJECT-ID]/promptpilot-backend
```

### Step 2: Deploy
```bash
gcloud run deploy promptpilot-backend \
  --image gcr.io/[PROJECT-ID]/promptpilot-backend \
  --platform managed \
  --region us-central1 \
  --allow-unauthenticated \
  --set-env-vars ENV=production,WEB_CONCURRENCY=4 \
  --set-secrets DATABASE_URL=supabase-db-url:latest,SECRET_KEY=app-secret-key:latest \
  --memory 512Mi \
  --cpu 1 \
  --max-instances 10 \
  --timeout 300
```

### Step 3: Configure Health Checks
```bash
gcloud run services update promptpilot-backend \
  --health-check-path=/health/ready \
  --health-check-interval=60s
```

</details>

<details>
<summary><b>AWS ECS (Fargate)</b></summary>

### Prerequisites
- AWS CLI configured
- ECR repository created
- ECS cluster created

### Step 1: Build and Push Image
```bash
# Login to ECR
aws ecr get-login-password --region us-east-1 | docker login --username AWS --password-stdin [ACCOUNT].dkr.ecr.us-east-1.amazonaws.com

# Build image
docker build -t promptpilot-backend .

# Tag and push
docker tag promptpilot-backend:latest [ACCOUNT].dkr.ecr.us-east-1.amazonaws.com/promptpilot-backend:latest
docker push [ACCOUNT].dkr.ecr.us-east-1.amazonaws.com/promptpilot-backend:latest
```

### Step 2: Create Task Definition
```json
{
  "family": "promptpilot-backend",
  "networkMode": "awsvpc",
  "requiresCompatibilities": ["FARGATE"],
  "cpu": "512",
  "memory": "1024",
  "containerDefinitions": [
    {
      "name": "backend",
      "image": "[ACCOUNT].dkr.ecr.us-east-1.amazonaws.com/promptpilot-backend:latest",
      "portMappings": [
        {
          "containerPort": 8000,
          "protocol": "tcp"
        }
      ],
      "healthCheck": {
        "command": ["CMD-SHELL", "curl -f http://localhost:8000/health || exit 1"],
        "interval": 30,
        "timeout": 5,
        "retries": 3,
        "startPeriod": 60
      },
      "environment": [
        {"name": "ENV", "value": "production"},
        {"name": "WEB_CONCURRENCY", "value": "4"}
      ],
      "secrets": [
        {"name": "DATABASE_URL", "valueFrom": "arn:aws:secretsmanager:..."},
        {"name": "SECRET_KEY", "valueFrom": "arn:aws:secretsmanager:..."}
      ],
      "logConfiguration": {
        "logDriver": "awslogs",
        "options": {
          "awslogs-group": "/ecs/promptpilot-backend",
          "awslogs-region": "us-east-1",
          "awslogs-stream-prefix": "ecs"
        }
      }
    }
  ]
}
```

### Step 3: Create Service
```bash
aws ecs create-service \
  --cluster promptpilot-cluster \
  --service-name backend \
  --task-definition promptpilot-backend:1 \
  --desired-count 2 \
  --launch-type FARGATE \
  --network-configuration "awsvpcConfiguration={subnets=[subnet-xxx],securityGroups=[sg-xxx],assignPublicIp=ENABLED}"
```

</details>

---

## 🔐 SECRETS MANAGEMENT

### Generate All Required Secrets
```bash
# Run this script to generate all secrets at once
python -c "
import secrets

secrets_to_generate = [
    'SECRET_KEY',
    'AEGIS_MASTER_KEY',
    'AUDIT_LOG_HMAC_SECRET',
    'SEM_CACHE_HMAC_SECRET',
    'LOGGING_USER_ID_SALT',
]

print('# Generated secrets (SAVE THESE SECURELY):')
print('# ' + '='*60)
for name in secrets_to_generate:
    value = secrets.token_hex(32)
    print(f'{name}={value}')
"
```

### Secret Injection by Platform

| Platform | Method |
|----------|--------|
| **Railway** | Dashboard → Variables or `railway variables set` |
| **Render** | Dashboard → Environment → Environment Variables |
| **Cloud Run** | Secret Manager + `--set-secrets` flag |
| **ECS** | AWS Secrets Manager + task definition secrets |
| **Kubernetes** | `kubectl create secret` + env from secret |

---

## 🗄️ DATABASE MIGRATIONS

### Pre-Deploy Migration Check
```bash
# 1. Check current migration state
alembic current

# 2. Check if any pending migrations
alembic check

# 3. If migrations pending, generate and review
alembic revision --autogenerate -m "production_sync"

# 4. Review the generated migration in alembic/versions/
# Verify it only adds missing columns, doesn't drop data

# 5. Test on staging first
DATABASE_URL=postgresql://staging-db alembic upgrade head

# 6. Once verified, apply to production
DATABASE_URL=postgresql://production-db alembic upgrade head
```

### Zero-Downtime Migration Strategy
```bash
# For schema changes that break backwards compatibility:

# Step 1: Deploy code that works with OLD and NEW schema
# Step 2: Run migration to add new columns/tables
# Step 3: Deploy code that uses NEW schema
# Step 4: Run cleanup migration to remove old columns (weeks later)
```

---

## 🔍 POST-DEPLOYMENT VERIFICATION

### 1. Health Checks
```bash
# Basic health
curl https://your-domain.com/health
# Expected: {"status":"healthy",...}

# Readiness check
curl https://your-domain.com/health/ready
# Expected: {"status":"ready","database":"ok","redis":"ok",...}

# Deep health (requires auth)
curl -H "Authorization: Bearer YOUR_JWT" https://your-domain.com/health/deep
```

### 2. Extension Authentication Flow
```bash
# 1. Open VS Code
# 2. Install extension from VSIX or marketplace
# 3. Run command: "PromptPilot: Sign In"
# 4. Verify browser opens to your-domain.com
# 5. Complete sign-in flow
# 6. Verify extension shows "Signed in as [email]"
```

### 3. API Endpoints
```bash
# Test analyze-prompt endpoint
curl -X POST https://your-domain.com/analyze-prompt \
  -H "Authorization: Bearer YOUR_JWT" \
  -H "Content-Type: application/json" \
  -d '{"prompt":"Test prompt","model":"gpt-4"}'
```

### 4. Monitoring Setup
```bash
# Check Sentry integration
curl https://your-domain.com/test-sentry-error  # Should trigger test error

# Check metrics endpoint
curl https://your-domain.com/metrics  # Prometheus metrics
```

---

## 📊 SCALING CONFIGURATION

### Connection Pool Sizing

| Supabase Tier | Max Connections | `SUPABASE_MAX_CONNECTIONS` | `WEB_CONCURRENCY` |
|---------------|-----------------|----------------------------|-------------------|
| Free          | 60              | 50                         | 2-4               |
| Pro           | 120             | 110                        | 4-8               |
| Supavisor     | 500+            | 400                        | 8-16              |

### Vertical Scaling (Resources per Instance)

| Traffic Level | CPU | Memory | Workers |
|---------------|-----|--------|---------|
| < 10 req/s    | 0.5 | 512MB  | 2       |
| 10-50 req/s   | 1   | 1GB    | 4       |
| 50-100 req/s  | 2   | 2GB    | 8       |
| 100-500 req/s | 4   | 4GB    | 16      |

### Horizontal Scaling
- **Railway**: Auto-scaling available on Pro plan
- **Render**: Auto-scaling with custom rules
- **Cloud Run**: `--max-instances` flag
- **ECS/K8s**: Horizontal Pod Autoscaler (HPA)

---

## 🚨 ROLLBACK PROCEDURE

### Quick Rollback (< 5 minutes)
```bash
# Railway
railway rollback [deployment-id]

# Render
# Use dashboard: Deployments → Previous Version → Deploy

# Cloud Run
gcloud run services update-traffic promptpilot-backend --to-revisions=[PREVIOUS_REVISION]=100

# ECS
aws ecs update-service --cluster [cluster] --service backend --task-definition [previous-definition]
```

### Database Rollback
```bash
# Only if migration caused issues
alembic downgrade -1  # Roll back one migration
alembic downgrade [revision_id]  # Roll back to specific revision
```

---

## 📈 MONITORING & ALERTS

### Key Metrics to Monitor
- **Uptime**: Target 99.9% (43 minutes downtime/month)
- **Latency P95**: < 500ms for `/analyze-prompt`
- **Error Rate**: < 0.1% (1 error per 1000 requests)
- **Database Connections**: < 80% of pool size
- **Redis Hit Rate**: > 90%
- **LLM Provider Availability**: 100% (with fallbacks)

### Recommended Alerts
```yaml
# Example: Sentry Alert Rules
- name: High Error Rate
  conditions:
    - error_count > 100 per minute
  actions:
    - notify: slack
    - notify: pagerduty

- name: Slow Response Times
  conditions:
    - p95_latency > 2s for 5 minutes
  actions:
    - notify: slack

- name: Health Check Failing
  conditions:
    - health_check_fail for 3 checks
  actions:
    - notify: pagerduty
```

---

## 🆘 TROUBLESHOOTING

### Backend Won't Start

**Symptom**: `RuntimeError: Database schema out of sync`
```bash
# Fix: Apply missing migrations
alembic upgrade head
```

**Symptom**: `Connection pool exhausted`
```bash
# Fix: Reduce WEB_CONCURRENCY or upgrade Supabase tier
railway variables set WEB_CONCURRENCY=2
```

**Symptom**: `Redis timeout`
```bash
# Fix: Check Upstash is running, or use Redis fallback
# Backend should gracefully degrade
```

### Health Check Returns 503

**Check 1**: Database connectivity
```bash
psql $DATABASE_URL -c "SELECT 1"
```

**Check 2**: Redis connectivity
```bash
redis-cli -u $REDIS_URL ping
```

### Extension Can't Connect

**Check 1**: Backend is reachable
```bash
curl https://your-domain.com/health
```

**Check 2**: CORS configured
```bash
# Verify ALLOWED_ORIGINS includes your frontend domain
railway variables get ALLOWED_ORIGINS
```

**Check 3**: Supabase auth working
```bash
# Test JWT validation
curl -X GET https://your-domain.com/user/subscription \
  -H "Authorization: Bearer YOUR_JWT"
```

---

## 📝 POST-DEPLOY CHECKLIST

- [ ] Health checks pass (`/health`, `/health/ready`)
- [ ] Sentry receiving events
- [ ] Logs flowing to monitoring system
- [ ] Extension authentication works
- [ ] Smoke tests pass
- [ ] Database migrations applied
- [ ] Connection pool not exhausted
- [ ] Redis cache working
- [ ] LLM providers responding
- [ ] Billing webhooks processing
- [ ] WebSocket connections stable
- [ ] Team notified of deployment
- [ ] Deployment tagged in git (`git tag v1.0.0`)

---

**Deployment Complete!** 🎉

Monitor for 24-48 hours before marking as stable.

Report any issues to: [your-team-slack-channel]
