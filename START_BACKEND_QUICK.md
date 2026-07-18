# Quick Backend Startup Guide

## ✅ Fixed Issue
Added missing WebSocket settings to `config/settings.py`:
- `ws_conn_rate_limit`
- `ws_conn_rate_window`

## Start Backend (Simple)

**Open new terminal and run:**
```bash
cd C:\Users\omkar\OneDrive\Desktop\Agent_Promte
python api.py
```

**Wait for this message:**
```
INFO:     Uvicorn running on http://127.0.0.1:8000 (Press CTRL+C to quit)
```

## Expected Warnings (Safe to Ignore in Dev)

These warnings appear but don't stop the backend:
```
PRICING AUDIT: ... using blended rate
LOGGING_USER_ID_SALT is not set
SEM_CACHE_HMAC_SECRET is not set
```

**These are production warnings** - backend still works in development mode.

## Verify Backend is Running

**Option 1: Browser**
- Open: http://127.0.0.1:8000/docs
- Should see FastAPI Swagger UI

**Option 2: PowerShell**
```powershell
curl http://127.0.0.1:8000/health -UseBasicParsing
```

**Option 3: Check Process**
```powershell
netstat -ano | findstr :8000
```

## After Backend Starts

1. **Reload VS Code:** `Ctrl+Shift+P` → `Developer: Reload Window`
2. **Check extension logs:** Should see `[eventClient] connected`
3. **Click Optimize button** → Should work now! ✅

## Troubleshooting

### Backend Starts But Extension Can't Connect

**Check extension setting:**
1. `Ctrl+,` → Search "universal-ai"
2. Verify `apiBaseUrl` = `http://127.0.0.1:8000`
3. Reload window

### Port 8000 Already in Use

```bash
# Find process
netstat -ano | findstr :8000

# Kill it (replace <PID>)
taskkill /PID <PID> /F

# Start backend again
python api.py
```

### Database Error

```bash
# Initialize database
python init_db.py

# Then start backend
python api.py
```

## Quick Test

After backend starts, test with curl:
```powershell
$body = @{
    prompt = "Test prompt"
} | ConvertTo-Json

Invoke-WebRequest -Uri "http://127.0.0.1:8000/api/analyze" `
    -Method POST `
    -ContentType "application/json" `
    -Body $body
```

Should return analysis JSON ✅

## Production Setup (Optional)

For production deployment, set these environment variables:

```bash
# Required for production
set LOGGING_USER_ID_SALT=<random-32-char-string>
set SEM_CACHE_HMAC_SECRET=<random-32-char-hex>
set DATABASE_URL=<your-postgres-url>

# Then start
python api.py
```

---

**Next:** Once backend is running, extension buttons will respond immediately!
