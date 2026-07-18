# PromptPilot VS Code Extension — Quick Test Guide

**Version:** 2.0.0 | **Time Required:** 15 minutes

---

## 1. Installation (2 min)

```bash
cd extension-vscode
npm ci && npm run build:prod && npm run package
code --install-extension promptpilot-vscode-2.0.0.vsix
```

**✅ Check:** Extension appears in Extensions panel, "AI Runtime Console" icon visible

---

## 2. Authentication (2 min)

**Command Palette** → `Universal AI: Sign In`

**✅ Check:** 
- Browser opens, sign in completes
- Message: "✅ Signed in successfully!"
- Panel shows your plan (Free/Pro)

---

## 3. Core Optimization (3 min)

1. **Select code** in any file (5-20 lines)
2. Press **`Ctrl+Shift+O`** (or `Cmd+Shift+O` on Mac)

**✅ Check:**
- Panel opens with optimization results
- Shows: tokens before/after, savings, confidence
- "Send to Claude" button appears

---

## 4. Context Management (2 min)

**Right-click folder** in Explorer:
- `Lock Folder to Context` → Only this folder used
- `Exclude Folder from Context` → Folder ignored
- `Clear Context Lock` → Reset to automatic

**✅ Check:** Optimization respects locked/excluded folders

---

## 5. Security Testing (2 min)

Try optimizing this prompt:
```
API_KEY="sk-abc123def456"
AWS_SECRET="AKIAIOSFODNN7EXAMPLE"
```

**✅ Check:** 
- Blocked with warning
- Lists detected secrets
- View log: `Universal AI: View Security Audit Log`

---

## 6. ROI Dashboard (1 min)

Press **`Ctrl+8`** → ROI Dashboard opens

**✅ Check:** Shows total savings, token reduction %, request count

Press **`Ctrl+9`** → AI Efficiency Score

**✅ Check:** Shows grade (A+ to D) with breakdown

---

## 7. Settings (1 min)

`Ctrl+,` → Search "universal-ai"

**Test:** Change `pricingModel` to different models  
**✅ Check:** Cost calculations update

---

## 8. Pro Features (2 min - Optional)

`Universal AI: Open Billing` → Upgrade to Pro

**Test card:** `4242 4242 4242 4242`

**✅ Check:**
- Plan upgrades instantly
- Message: "🎉 You're now on the Pro plan!"
- Pro features unlocked

---

## 9. AI Tool Integration (1 min - Optional)

After optimization, click **"Send to Claude"**

**✅ Check:** 
- Opens Claude Desktop with optimized prompt
- Status bar shows "🔍 Monitoring task..."

---

## 10. Troubleshooting Tests (2 min)

**Disconnect network** → Try optimization  
**✅ Check:** Status bar shows "OFFLINE", graceful error

**Sign out** → `Universal AI: Sign Out`  
**✅ Check:** Token cleared, panel shows unauthenticated state

---

## Quick Command Reference

| Command | Shortcut | Purpose |
|---------|----------|---------|
| Optimize Selection | `Ctrl+Shift+O` | Optimize selected code |
| ROI Dashboard | `Ctrl+8` | View savings |
| AI Score | `Ctrl+9` | View efficiency grade |
| Sign In | — | Browser OAuth login |
| Sign Out | — | Clear credentials |

---

## Expected Performance

- **Optimization:** <5 seconds for typical prompts
- **Cache hit:** <500ms instant response
- **Memory:** <500 MB after 100+ optimizations

---

## Common Issues

**"Backend API unavailable"** → Check backend running on port 8000  
**"Session expired"** → JWT refresh failed, sign in again  
**Security blocks prompts** → Remove secrets from prompt text  
**No file picker** → Enable in settings: `enableFilePicker = true`

---

## Pass Criteria

✅ All 9 core tests pass (Test 8 optional for Free users)  
✅ No console errors in Developer Tools  
✅ Optimization completes in <10 seconds  
✅ Token counts accurate (compare to manual count)  
✅ Security blocks actual secrets  
✅ ROI calculations visible and accurate

---

**Full detailed guide:** `VSCODE_EXTENSION_MANUAL_TESTING_GUIDE.md`
