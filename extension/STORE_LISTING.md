# Prompt Intelligence Platform - Extension Store Listing

## Description

**Prompt Intelligence** is an enterprise-grade browser extension designed to analyze, optimize, and enforce compliance on prompts sent to major AI chat platforms. 

By integrating directly into your daily AI workflows, the extension helps teams maintain a high return on investment (ROI), prevent data leakage, and ensure that AI interactions align with corporate governance standards.

**Key Features:**
- **Real-Time Prompt Optimization:** Analyzes your text against configured guidelines to suggest improvements before you submit.
- **Architect Rule Breakdown:** Provides actionable, criteria-based feedback (e.g., persona definition, system boundaries) for complex architectural prompts.
- **Enterprise-Grade Security:** Utilizes session-bound, AES-GCM encrypted local storage for all active session data. 
- **Seamless Integration:** Operates directly over supported AI chat interfaces without disrupting normal usage.

---

## Reviewer Notes & Permissions Justification

This extension handles sensitive corporate data and is built with a strictly fail-closed, high-security architecture. Please review the following justifications for requested permissions.

### 1. `storage`
- **Justification:** Required to save user session states, per-site feature toggles, and UI configurations. 
- **Security Note:** Sensitive data is never stored in plaintext `localStorage`. The extension implements a `SecureTokenStore` that encrypts active sessions at rest using non-extractable, session-bound AES-GCM keys. Stale data is automatically garbage-collected.

### 2. `host_permissions` (`https://*/*`)
- **Justification:** The extension must communicate securely with the enterprise's custom-deployed Prompt Intelligence Backend API (`VITE_API_BASE_URL`). Because enterprise customers deploy the backend on their own subdomains (e.g., `https://pi.internal.example.com`), explicit host permissions across HTTPS are required to allow cross-origin API calls from the content scripts and service worker.
- **Security Note:** The extension does **not** read arbitrary site contents across all domains. Content scripts are strictly injected into specific, whitelisted AI chat interfaces at build time.

### 3. Content Scripts
- **Justification:** Required to overlay the inline UI (floating buttons, suggestion blocks, and compliance metrics) onto supported AI chat platforms.
- **Security Note:** We enforce a strict Content Security Policy (CSP). The extension is highly resilient against DOM-based XSS attacks as it strictly uses safe DOM node manipulation (`document.createElement`) and explicitly avoids `innerHTML` or `insertAdjacentHTML`.

## Privacy Policy Summary
The extension transmits text selections strictly to the configured backend API for analysis. It does not track general browsing history, nor does it sell data. All communications are secured over TLS, and persistent local data is encrypted. For full details, please refer to our Privacy Policy.
