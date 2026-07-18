# Fix: Extension Buttons Not Responding

## 🔴 Problem
Clicking "Optimize", "Send", "Plan", "Replay", or "Context" buttons → No response

## 🔍 Root Cause
**Backend API is not running!** 

The extension expects the backend at `http://127.0.0.1:8000` but connection failed:
```
Unable to connect to the remote server
```

## ✅ Solution: Start the Backend

### Step 1: Check if backend is running
```powershell
curl http://127.0.0.1:8000/health -UseBasicParsing
```

**If you see connection error** → Backend is not running (this is your issue)

---

### Step 2: Start the Backend API

**Option A: Quick Start (Development)**
```bash
# In project root directory
python api.py
```

**Option B: With Environment Variables**
```bash
# Set environment first
set DATABASE_URL=postgresql://username:password@localhost/prompt_intelligence
set OPENAI_API_KEY=your_key_here

# Start backend
python api.py
```

**Option C: Using uvicorn directly**
```bash
uvicorn api:app --reload --host 127.0.0.1 --port 8000
```

---

### Step 3: Verify Backend is Running

Open browser: http://127.0.0.1:8000/docs

**Expected:** FastAPI Swagger UI loads ✅

---

### Step 4: Reload VS Code Extension

1. Open Command Palette (`Ctrl+Shift+P`)
2. Run: `Developer: Reload Window`
3. Wait for extension to activate
4. Check status: `[eventClient] connected` should appear in logs

---

### Step 5: Test Buttons

1. Click **Optimize** button
2. Enter a prompt
3. Should now respond with optimization results ✅

---

## 🔧 Alternative: Change API URL

If backend runs on different port/host:

1. Open Settings: `Ctrl+,`
2. Search: `universal-ai.apiBaseUrl`
3. Change to your backend URL (e.g., `http://localhost:3000`)
4. Reload window

---

## 🐛 Still Not Working?

### Check Console for Errors

1. `Ctrl+Shift+I` → Developer Tools
2. Console tab
3. Look for network errors

### Common Issues:

**1. Port 8000 Already in Use**
```bash
# Find process using port 8000
netstat -ano | findstr :8000

# Kill process (replace PID)
taskkill /PID <PID> /F

# Start backend again
python api.py
```

**2. Database Not Set Up**
```bash
# Initialize database first
python init_db.py

# Then start backend
python api.py
```

**3. Missing Dependencies**
```bash
pip install -r requirements.txt
```

---

## ✅ Success Checklist

- [ ] Backend responds at http://127.0.0.1:8000/health
- [ ] Extension shows: `[eventClient] connected`
- [ ] Status bar shows "ONLINE" (not "OFFLINE")
- [ ] Clicking "Optimize" opens input field
- [ ] Optimization returns results with token counts

---

## Quick Test Command

Run this in PowerShell to check backend status:
```powershell
try {
    $response = Invoke-WebRequest -Uri "http://127.0.0.1:8000/health" -UseBasicParsing
    Write-Host "✅ Backend is running!" -ForegroundColor Green
    Write-Host "Status: $($response.StatusCode)"
} catch {
    Write-Host "❌ Backend is NOT running!" -ForegroundColor Red
    Write-Host "Start it with: python api.py"
}
```

---

## Expected Startup Logs (Backend)

When backend starts correctly:
```
INFO:     Started server process [12345]
INFO:     Waiting for application startup.
INFO:     Application startup complete.
INFO:     Uvicorn running on http://127.0.0.1:8000
```

## Expected Extension Logs (After Backend Starts)

```
[eventClient] connecting to ws://127.0.0.1:8000/ws
[eventClient] connected
[extension] activated
```

---

**Next:** Once backend is running, all buttons will work immediately! 🚀
