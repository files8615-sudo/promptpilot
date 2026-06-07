# Security Policy

## Supported Versions

| Version | Supported |
|---|---|
| 0.2.x (latest) | ✅ Active |
| 0.1.x | ❌ No longer supported |

---

## Reporting a Vulnerability

**Do not file a public GitHub issue for security vulnerabilities.**

Email **security@your-org.com** with:
- Description of the vulnerability
- Steps to reproduce
- Potential impact assessment
- (Optional) suggested fix

We will acknowledge within **48 hours** and aim to patch within **7 days** for critical issues.

---

## Security Architecture

### Credential Storage

| What | Where | Plain-text risk |
|---|---|---|
| API tokens | VS Code SecretStorage (OS Keychain / Credential Manager / libsecret) | None |
| In-memory token cache | Zustand store (process memory only) | Cleared on deactivate |
| JWT refresh tokens | OS SecretStorage | None |

Tokens are **never** written to:
- VS Code workspace settings (`settings.json`)
- Extension state (`globalState`)
- Log files or output channels

### Prompt Security Gate

Every prompt passes through `SecurityGuard.checkPrompt()` before leaving the extension:

1. **Encoding attack strip** — Unicode bidi overrides and zero-width characters are removed
2. **Obfuscation detection** — Base64 blobs, hex sequences, and URL-encoded injections are flagged
3. **Secret detection** — 20 regex patterns covering AWS, OpenAI, Anthropic, GitHub, Stripe, Slack, HuggingFace, Supabase, bearer tokens, database URLs, private key headers, and generic `SECRET=` assignments
4. **Prompt injection blocking** — System override phrases, role hijacks, DAN jailbreaks, `[INST]` tags, persona injections, and goal overrides are detected and blocked (or sanitized, configurable)
5. **Token budget enforcement** — Prompts are hard-capped at 8,000 tokens with safe word-boundary truncation

If a **critical** finding (secret or encoding attack) is detected, the upload is **hard-blocked** with no user override.

For **high-severity** findings (injection patterns, token budget exceeded), a VS Code modal dialog is shown and the user must confirm before the request proceeds.

### Sensitive File Filtering

The workspace file picker filters out 30+ sensitive path patterns before any file is shown to the user:

`.env`, `.env.*`, `*.pem`, `*.key`, `*.pfx`, `*.p12`, `id_rsa*`, `id_ed25519*`, `id_ecdsa*`, `.ssh/`, `authorized_keys`, `.gnupg/`, `.netrc`, `credentials`, `secrets.*`, `serviceaccount*.json`, `*.jks`, `.aws/credentials`, `kubeconfig`, `terraform.tfvars`, `.vault-token`, `htpasswd`, `shadow`, `passwd`

These files are **silently dropped** — they never appear in the UI.

### Response Validation

All LLM responses are sanitized before display:
- Bidi/zero-width characters stripped
- Unsafe tool-call payloads (`<tool_call>`, `{"tool":`, etc.) replaced with `[TOOL CALL BLOCKED]`
- Secret patterns are redacted with `[REDACTED]`

### Workspace Isolation

In **Untrusted** workspaces:
- No files are enumerated or uploaded
- Only manually pasted text can be analyzed
- The file picker is hidden

### Audit Log

Security events are written to an in-memory audit log (max 500 entries, cleared on deactivate):
- All log entries are scrubbed — secrets are represented only as `first4***last2`
- The log is viewable via **"Universal AI: View Security Audit Log"** in the VS Code Output panel
- The log is **never persisted to disk**

---

## Privacy

### Data Collected

| Data | Sent to | Purpose |
|---|---|---|
| Prompt text (sanitized) | Your configured backend | Optimization |
| Selected workspace file paths | Your configured backend | Context |
| JWT token | Your configured backend | Authentication |

### Data NOT Collected

- No telemetry is sent to any third party by this extension
- No usage analytics, crash reports, or error telemetry
- No data is sent to the extension publisher

### Backend

The extension communicates with the backend you configure in `universal-ai.apiBaseUrl`. The default is `http://127.0.0.1:8000` (local only). For remote backends, HTTPS is enforced — HTTP is rejected for non-localhost URLs.

---

## Dependency Security

Dependencies are audited on every CI run:
```bash
npm audit --audit-level=high
```

The release pipeline blocks publication if any high-severity vulnerability is found.

Runtime dependencies (`package.json > dependencies`) are minimal:
- `axios` — HTTP client
- `zustand` — In-memory state

All other packages are `devDependencies` and are **not shipped** in the VSIX.

---

## VSIX Integrity

Every release includes a `checksums.sha256.txt` in the GitHub Release assets. Verify before installing:
```bash
sha256sum universal-ai-extension-X.Y.Z.vsix
# compare with the hash in checksums.sha256.txt
```
