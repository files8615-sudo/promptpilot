# DigitalOcean Deployment Guide
## PromptPilot Backend — api.promptpilotai.tech

**Stack**: FastAPI · Supabase · Upstash Redis · Docker · Nginx · Let's Encrypt  
**Date**: 2026-07-18

---

## Overview

This guide deploys the backend on a single DigitalOcean Droplet using Docker Compose.  
The app connects to **external** Supabase (Postgres) and **external** Upstash (Redis) — 
so the Docker Compose only runs: **api**, **worker-fast**, **worker-heavy**, **worker-optimization**.  
The `db`, `pgbouncer`, `redis-queue`, `redis-cache` services in docker-compose.yml are for 
local dev only and are **not started** in production.

---

## Phase 1 – SSH Into Your Droplet

```bash
ssh root@<YOUR_DROPLET_IP>
```

Verify you're in:
```bash
pwd
# /root
```

---

## Phase 2 – Install Prerequisites

```bash
# Update system
apt update && apt upgrade -y

# Install Docker
curl -fsSL https://get.docker.com | sh

# Install Docker Compose plugin
apt install docker-compose-plugin -y

# Verify
docker --version
docker compose version
```

---

## Phase 3 – Clone the Repository

```bash
cd ~
git clone https://github.com/files8615-sudo/agent-prompt-saas.git Agent_Promte
cd Agent_Promte
```

Verify latest code:
```bash
git log --oneline -5
```

You should see:
```
b4e53e8 Production ready backend deployment
```

---

## Phase 4 – Verify Project Files

```bash
ls -la
```

Confirm these exist:
- `docker-compose.yml`
- `Dockerfile`
- `Dockerfile.worker`
- `requirements.txt`
- `api.py`
- `alembic/`
- `.env.docker`
- `.env.production.template`

---

## Phase 5 – Create the Production Environment File

Copy the docker template:
```bash
cp .env.docker .env.production
nano .env.production
```

Fill in **every** value below (use your ROTATED credentials):

```bash
# ── App Identity ─────────────────────────────────────────────
ENV=production
DOCKER_ENV=true
PYTHONUNBUFFERED=1
DEBUG_ENV=false

# ── LLM Providers (use ROTATED keys) ──────────────────────────
OPENAI_API_KEY=sk-proj-<YOUR_NEW_KEY>
OPENAI_MODEL=gpt-4o
ANTHROPIC_API_KEY=sk-ant-<YOUR_NEW_KEY>
ANTHROPIC_MODEL=claude-3-5-sonnet-20241022
GEMINI_API_KEY=<YOUR_NEW_KEY>
GEMINI_MODEL=gemini-1.5-flash
GROQ_API_KEY=gsk_<YOUR_NEW_KEY>
GROQ_MODEL=llama-3.3-70b-versatile
OLLAMA_BASE_URL=

# ── Database (External Supabase — use ROTATED password) ────────
POSTGRES_USER=appuser
POSTGRES_PASSWORD=<ROTATED_SUPABASE_PASSWORD>
DATABASE_URL=postgresql://postgres.<YOUR_REF>:<ROTATED_PASSWORD>@aws-0-<REGION>.pooler.supabase.com:6543/postgres
DATABASE_READONLY_URL=postgresql://postgres.<YOUR_REF>:<ROTATED_PASSWORD>@aws-0-<REGION>.pooler.supabase.com:6543/postgres
SUPABASE_MAX_CONNECTIONS=50
DB_POOL_SIZE=25
DB_MAX_OVERFLOW=10

# ── Redis (External Upstash — use ROTATED credentials) ─────────
REDIS_URL=rediss://default:<ROTATED_TOKEN>@<YOUR_HOST>.upstash.io:6379
REDIS_QUEUE_URL=rediss://default:<ROTATED_TOKEN>@<YOUR_HOST>.upstash.io:6379
REDIS_CACHE_URL=rediss://default:<ROTATED_TOKEN>@<YOUR_HOST>.upstash.io:6379
REDIS_PASSWORD=<ROTATED_TOKEN>
CELERY_BROKER_URL=rediss://default:<ROTATED_TOKEN>@<YOUR_HOST>.upstash.io:6379/0
CELERY_RESULT_BACKEND=rediss://default:<ROTATED_TOKEN>@<YOUR_HOST>.upstash.io:6379/1

# ── Security Secrets (generate fresh ones below) ───────────────
SECRET_KEY=<RUN: python3 -c "import secrets; print(secrets.token_hex(32))">
AUDIT_LOG_HMAC_SECRET=<RUN: python3 -c "import secrets; print(secrets.token_hex(32))">
CAPABILITY_BROKER_SECRET=<RUN: python3 -c "import secrets; print(secrets.token_hex(32))">
SEM_CACHE_HMAC_SECRET=<RUN: python3 -c "import secrets; print(secrets.token_hex(32))">
REQUEST_SIGNING_SECRET=<RUN: python3 -c "import secrets; print(secrets.token_hex(32))">
INTERNAL_SERVICE_HMAC_SECRET=<RUN: python3 -c "import secrets; print(secrets.token_hex(32))">
AEGIS_MASTER_KEY=<RUN: python3 -c "import secrets; print(secrets.token_hex(32))">
LOGGING_USER_ID_SALT=<RUN: python3 -c "import secrets; print(secrets.token_hex(32))">
JWT_PUBLIC_KEY_PEM=

# ── Supabase Auth ───────────────────────────────────────────────
SUPABASE_URL=https://<YOUR_REF>.supabase.co
SUPABASE_ANON_KEY=<YOUR_ANON_KEY>
SUPABASE_JWT_SECRET=<YOUR_JWT_SECRET>
ACCESS_TOKEN_EXPIRE_MINUTES=30

# ── Payments ────────────────────────────────────────────────────
STRIPE_SECRET_KEY=sk_live_<YOUR_KEY>
STRIPE_WEBHOOK_SECRET=whsec_<YOUR_SECRET>
RAZORPAY_KEY_ID=rzp_live_<YOUR_ID>
RAZORPAY_KEY_SECRET=<YOUR_SECRET>

# ── CORS ────────────────────────────────────────────────────────
STRICT_CORS=true
ALLOWED_ORIGINS=https://api.promptpilotai.tech,https://promptpilotai.tech
ALLOWED_EXTENSION_ORIGINS=chrome-extension://your-extension-id

# ── Observability ───────────────────────────────────────────────
SENTRY_DSN=https://<KEY>@o<ORG>.ingest.sentry.io/<PROJECT>
SENTRY_TRACES_SAMPLE_RATE=0.05
OTEL_EXPORTER_OTLP_ENDPOINT=
SLACK_WEBHOOK_URL=
PAGERDUTY_ROUTING_KEY=

# ── Feature Flags ───────────────────────────────────────────────
ENABLE_LOADTEST_BYPASS=false
ENABLE_PROMPT_ENGINE=0
TEST_MODE=false
ENABLE_CHAOS=false
LOAD_TEST_BYPASS_TOKEN=<RUN: python3 -c "import secrets; print(secrets.token_hex(32))">
```

Save and exit: `Ctrl+O` → `Enter` → `Ctrl+X`

Protect the file:
```bash
chmod 600 .env.production
```

**Generate all secrets at once** (run each, copy into .env.production):
```bash
for label in SECRET_KEY AUDIT_LOG_HMAC_SECRET CAPABILITY_BROKER_SECRET \
             SEM_CACHE_HMAC_SECRET REQUEST_SIGNING_SECRET \
             INTERNAL_SERVICE_HMAC_SECRET AEGIS_MASTER_KEY \
             LOGGING_USER_ID_SALT LOAD_TEST_BYPASS_TOKEN; do
  echo "$label=$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
done
```

---

## Phase 6 – Create a Production Docker Compose Override

Since this production server uses **external** Supabase and Upstash, create a slim override 
that runs only the services you need:

```bash
cat > docker-compose.prod.yml << 'EOF'
services:

  api:
    env_file:
      - .env.production
    ports:
      - "127.0.0.1:8000:8000"
    restart: unless-stopped
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:8000/health"]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 40s

  worker-fast:
    env_file:
      - .env.production
    restart: unless-stopped

  worker-heavy:
    env_file:
      - .env.production
    restart: unless-stopped

  worker-optimization:
    env_file:
      - .env.production
    restart: unless-stopped
EOF
```

> This override disables `db`, `pgbouncer`, `redis-queue`, `redis-cache` since you use 
> Supabase + Upstash instead. The port is bound to `127.0.0.1` only — Nginx handles 
> public traffic.

---

## Phase 7 – Validate Docker Compose Config

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml config
```

No errors = ready to build.

---

## Phase 8 – Build the Images

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml build --no-cache
```

This takes 3–5 minutes. Watch for `Successfully built` or `writing image`.

---

## Phase 9 – Run Database Migrations

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml \
  run --rm api alembic upgrade head
```

Expected output ends with something like:
```
INFO  [alembic.runtime.migration] Running upgrade ... -> ..., fix_schema_drift
```

If it says `Target database is not up to date` or similar, check:
```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml \
  run --rm api alembic current
```

---

## Phase 10 – Start the Backend

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d \
  api worker-fast worker-heavy worker-optimization
```

Watch startup logs:
```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml logs -f api
```

You're looking for:
```
STARTUP [0/4]: PromptPilot API starting...
STARTUP [1/4]: Configuration validated
STARTUP [2/4]: Schema validation PASSED
STARTUP [3/4]: Database connection OK
Uvicorn running on http://0.0.0.0:8000
```

---

## Phase 11 – Verify Health Locally

```bash
curl http://localhost:8000/health
# Expected: {"status":"healthy","timestamp":"..."}

curl http://localhost:8000/health/ready
# Expected: {"status":"ready","database":"ok","redis":"ok"}
```

---

## Phase 12 – Install Nginx

```bash
apt update
apt install nginx -y
systemctl enable nginx
systemctl start nginx
```

---

## Phase 13 – Configure Nginx

```bash
cat > /etc/nginx/sites-available/api.promptpilotai.tech << 'EOF'
server {
    listen 80;
    server_name api.promptpilotai.tech;

    # Security headers
    add_header X-Frame-Options "DENY" always;
    add_header X-Content-Type-Options "nosniff" always;
    add_header X-XSS-Protection "1; mode=block" always;
    add_header Referrer-Policy "strict-origin-when-cross-origin" always;

    # API proxy
    location / {
        proxy_pass         http://127.0.0.1:8000;
        proxy_http_version 1.1;

        # WebSocket support
        proxy_set_header Upgrade    $http_upgrade;
        proxy_set_header Connection "upgrade";

        # Forward real client info
        proxy_set_header Host              $host;
        proxy_set_header X-Real-IP         $remote_addr;
        proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;

        # Timeouts (LLM streaming can be slow)
        proxy_connect_timeout  60s;
        proxy_send_timeout     300s;
        proxy_read_timeout     300s;

        # Buffer settings for streaming responses
        proxy_buffering       off;
        proxy_cache           off;

        # Max upload size (prompts + attachments)
        client_max_body_size  10M;
    }

    # Health check — no logging (reduces noise)
    location /health {
        proxy_pass http://127.0.0.1:8000/health;
        access_log off;
    }
}
EOF
```

Enable the site:
```bash
ln -s /etc/nginx/sites-available/api.promptpilotai.tech \
      /etc/nginx/sites-enabled/api.promptpilotai.tech

# Remove default site
rm -f /etc/nginx/sites-enabled/default

# Test config
nginx -t

# Reload
systemctl reload nginx
```

---

## Phase 14 – Configure DNS

In your domain registrar (or DNS provider), add an **A record**:

| Type | Host | Value | TTL |
|------|------|-------|-----|
| A | `api` | `<YOUR_DROPLET_IP>` | 300 |

Verify propagation:
```bash
# From your local machine:
nslookup api.promptpilotai.tech

# Or from the server:
dig api.promptpilotai.tech +short
```

Wait until it resolves to your Droplet IP before proceeding.

---

## Phase 15 – Install SSL (Let's Encrypt)

```bash
apt install certbot python3-certbot-nginx -y

# Get certificate — follow prompts, choose option 2 (redirect HTTP → HTTPS)
certbot --nginx -d api.promptpilotai.tech
```

Certbot will:
1. Verify domain ownership via HTTP challenge
2. Issue certificate
3. Automatically configure Nginx for HTTPS
4. Set up auto-renewal

Test auto-renewal:
```bash
certbot renew --dry-run
```

Verify HTTPS:
```bash
curl https://api.promptpilotai.tech/health
curl https://api.promptpilotai.tech/health/ready
```

---

## Phase 16 – Production Verification

Run these checks after deployment:

```bash
# 1. Liveness probe
curl -s https://api.promptpilotai.tech/health | python3 -m json.tool

# 2. Readiness probe (DB + Redis)
curl -s https://api.promptpilotai.tech/health/ready | python3 -m json.tool

# 3. OpenAPI docs accessible
curl -s -o /dev/null -w "%{http_code}" https://api.promptpilotai.tech/docs
# Expected: 200

# 4. Check running containers
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps

# 5. Check logs for errors
docker compose -f docker-compose.yml -f docker-compose.prod.yml logs --tail=50 api

# 6. Check certificate
curl -vI https://api.promptpilotai.tech/health 2>&1 | grep -E "SSL|subject|expire"
```

---

## Phase 17 – Enable Auto-Restart

The `docker-compose.prod.yml` override already sets `restart: unless-stopped` on all services.

Reload to apply:
```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

Enable Docker to start on system boot:
```bash
systemctl enable docker
```

Test reboot recovery:
```bash
reboot
# After reboot, SSH back in:
docker ps
# All containers should be running automatically
```

---

## Phase 18 – Firewall

```bash
ufw allow OpenSSH
ufw allow 80
ufw allow 443
ufw enable
ufw status
```

Expected output:
```
Status: active
To                         Action      From
--                         ------      ----
OpenSSH                    ALLOW       Anywhere
80/tcp                     ALLOW       Anywhere
443/tcp                    ALLOW       Anywhere
```

**Verify NOT exposed** (these should NOT be in the list):
- Port 5432 (PostgreSQL) — not running locally anyway
- Port 6379/6432 (Redis/PgBouncer) — not running locally anyway
- Port 8000 (API) — only accessible via Nginx on 80/443

---

## Phase 19 – Create a Deploy Script for Future Updates

```bash
cat > ~/deploy.sh << 'EOF'
#!/bin/bash
set -e

COMPOSE="docker compose -f docker-compose.yml -f docker-compose.prod.yml"
APP_DIR=~/Agent_Promte

echo "=== [1/5] Pulling latest code ==="
cd $APP_DIR
git pull origin main

echo "=== [2/5] Building new images ==="
$COMPOSE build --no-cache api worker-fast worker-heavy worker-optimization

echo "=== [3/5] Running migrations ==="
$COMPOSE run --rm api alembic upgrade head

echo "=== [4/5] Restarting services ==="
$COMPOSE up -d api worker-fast worker-heavy worker-optimization

echo "=== [5/5] Health check ==="
sleep 5
curl -sf http://localhost:8000/health && echo "✓ API is healthy" || echo "✗ API health check failed"
curl -sf http://localhost:8000/health/ready && echo "✓ Dependencies ready" || echo "✗ Readiness check failed"

echo "=== Deploy complete ==="
EOF

chmod +x ~/deploy.sh
```

Future deploys:
```bash
~/deploy.sh
```

---

## Troubleshooting

### Container exits immediately
```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml logs api
```
Common causes:
- Missing env var (look for `must be set` error)
- Schema validation failed (run migrations)
- Database connection refused (check Supabase credentials)

### 502 Bad Gateway from Nginx
```bash
# Check if API is actually running
curl http://localhost:8000/health

# Check Nginx error log
tail -50 /var/log/nginx/error.log
```

### Migration fails
```bash
# Check current migration state
docker compose -f docker-compose.yml -f docker-compose.prod.yml \
  run --rm api alembic current

# Check what migrations exist
docker compose -f docker-compose.yml -f docker-compose.prod.yml \
  run --rm api alembic history --verbose
```

### SSL certificate error
```bash
# Check cert status
certbot certificates

# Force renewal
certbot renew --force-renewal
systemctl reload nginx
```

### Check all container statuses
```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps -a
```

---

## Final Checklist

| Step | Check | Command |
|------|-------|---------|
| Code current | Latest commit visible | `git log --oneline -1` |
| Env file set | All secrets filled | `grep -c "CHANGE_ME" .env.production` should be 0 |
| Migrations | Schema in sync | `alembic upgrade head` exits 0 |
| Containers | All running | `docker ps` shows 4 containers |
| Health | Liveness OK | `curl localhost:8000/health` → 200 |
| Readiness | DB+Redis OK | `curl localhost:8000/health/ready` → 200 |
| Nginx | Config valid | `nginx -t` → ok |
| SSL | HTTPS works | `curl https://api.promptpilotai.tech/health` → 200 |
| Firewall | Only 22/80/443 | `ufw status` |
| Auto-restart | On reboot | `docker inspect api --format '{{.HostConfig.RestartPolicy.Name}}'` |

---

**Guide Version**: 1.0.0  
**Target**: DigitalOcean Droplet + api.promptpilotai.tech  
**Date**: 2026-07-18
