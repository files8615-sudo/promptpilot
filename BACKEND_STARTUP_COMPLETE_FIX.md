# Backend Startup - Complete Fix Guide

## ✅ Issues Fixed

1. **Missing `ws_conn_rate_limit` setting** → Added to `config/settings.py`
2. **Missing `AEGIS_MASTER_KEY`** → Added to `.env` file

## 🔴 Current Issue

Backend initializes routes but **hangs before starting Uvicorn server**.

### Symptoms:
- Routes register successfully
- No "Uvicorn running on..." message
- Port 8000 not responding
- Process hangs indefinitely

### Likely Causes:
1. **Database connection blocking** - PostgreSQL not available
2. **Redis connection timeout** - Redis not running
3. **Async initialization deadlock**

---

## 🚀 Quick Fix: Use SQLite (No External Dependencies)

### Step 1: Update .env for SQLite

Edit `.env` and change database to SQLite:

```bash
# Comment out PostgreSQL
# DATABASE_URL=postgresql://appuser:password@localhost:5432/appuser

# Use SQLite instead (no setup needed)
DATABASE_URL=sqlite:///./app.db

# Comment out Redis (optional, but recommended for simpler startup)
# REDIS_URL=redis://localhost:6379/0
```

### Step 2: Initialize SQLite Database

```bash
python init_db.py
```

Expected output:
```
Database tables created successfully!
```

### Step 3: Start Backend

```bash
python api.py
```

Expected output:
```
INFO:     Started server process [12345]
INFO:     Waiting for application startup.
INFO:     Application startup complete.
INFO:     Uvicorn running on http://127.0.0.1:8000 (Press CTRL+C to quit)
```

---

## 🐳 Alternative: Use Docker Compose (Full Stack)

If you need PostgreSQL and Redis:

```bash
# Start all services
docker-compose up -d

# Check services
docker-compose ps

# View logs
docker-compose logs -f api
```

This starts:
- PostgreSQL on port 5432
- Redis on port 6379
- Backend API on port 8000
- Frontend on port 5173

---

## 🔍 Diagnostic: Check What's Blocking

### Check if PostgreSQL is running:
```powershell
Test-NetConnection -ComputerName localhost -Port 5432
```

**If fails:** PostgreSQL not running → Use SQLite or start PostgreSQL

### Check if Redis is running:
```powershell
Test-NetConnection -ComputerName localhost -Port 6379
```

**If fails:** Redis not running → Comment out `REDIS_URL` in `.env`

---

## ✅ Minimal Configuration for Development

Create `.env.local` with minimal setup:

```bash
# === MINIMAL DEV CONFIG ===
ENV=development

# LLM Keys (at least one required)
OPENAI_API_KEY=sk-your-key-here
GROQ_API_KEY=gsk-your-key-here

# SQLite Database (no installation needed)
DATABASE_URL=sqlite:///./app.db

# Skip Redis (disables caching, but backend still works)
# REDIS_URL=

# Security Keys (auto-generated for dev)
SECRET_KEY=dev_secret_key_at_least_32_characters_long_for_development
AEGIS_MASTER_KEY=8acbd4489e747c82c507cea0424799e107c4d627cd9a240cbc249d7c084582c9
SEM_CACHE_HMAC_SECRET=dev_semantic_cache_hmac_secret_32chars
LOGGING_USER_ID_SALT=dev_logging_salt_for_gdpr_32chars

# Supabase (optional, can skip for local dev)
SUPABASE_URL=
SUPABASE_ANON_KEY=
SUPABASE_JWT_SECRET=

# CORS for VS Code extension
ALLOWED_ORIGINS=http://localhost:5173,http://localhost:3000
STRICT_CORS=false
```

Then:
```bash
# Initialize DB
python init_db.py

# Start backend
python api.py
```

---

## 🧪 Test Backend is Working

### Option 1: Browser
Open: http://127.0.0.1:8000/docs

Should see: FastAPI Swagger UI ✅

### Option 2: PowerShell
```powershell
curl http://127.0.0.1:8000/health -UseBasicParsing
```

Should return:
```json
{"status": "healthy"}
```

### Option 3: Check Port
```powershell
netstat -ano | findstr :8000
```

Should show: `LISTENING` on port 8000 ✅

---

## 🔧 If Backend Still Hangs

### Enable Debug Logging

Add to `.env`:
```bash
LOG_LEVEL=DEBUG
```

Then start and check logs:
```bash
python api.py 2>&1 | Tee-Object backend.log
```

Look for:
- Database connection errors
- Redis timeouts
- Async loop blocking

### Common Blocking Issues:

**1. Database Migration Blocking**
```bash
# Solution: Initialize DB first
python init_db.py
```

**2. Redis Connection Timeout**
```bash
# Solution: Disable Redis in .env
# REDIS_URL=
```

**3. Port 8000 Already in Use**
```powershell
# Find process
netstat -ano | findstr :8000

# Kill it
taskkill /PID <PID> /F
```

---

## 📋 Complete Startup Checklist

- [ ] `.env` file has `AEGIS_MASTER_KEY`
- [ ] `.env` file has valid `DATABASE_URL`
- [ ] Database initialized: `python init_db.py`
- [ ] At least one LLM API key set (OpenAI/Groq/Gemini)
- [ ] Port 8000 is free
- [ ] PostgreSQL running (if using PostgreSQL) OR using SQLite
- [ ] Start backend: `python api.py`
- [ ] See: "Uvicorn running on http://127.0.0.1:8000"
- [ ] Test: `curl http://127.0.0.1:8000/health`
- [ ] Returns: `{"status": "healthy"}`

---

## 🎯 After Backend Starts Successfully

1. **Reload VS Code:** `Ctrl+Shift+P` → `Developer: Reload Window`
2. **Check extension logs:** Should see `[eventClient] connected`
3. **Click Optimize button** → Should work! ✅
4. **Test optimization:** Select code and press `Ctrl+Shift+O`

---

## 💡 Pro Tip: Auto-Restart on Changes

For development, use:
```bash
uvicorn api:app --reload --host 127.0.0.1 --port 8000
```

This auto-restarts when you edit Python files!

---

**Next Steps:** Once backend responds on port 8000, the VS Code extension will connect automatically.
