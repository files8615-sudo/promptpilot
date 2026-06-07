# Changelog

All notable changes to **Universal AI Extension** are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).
Versioning follows [Semantic Versioning](https://semver.org/).

---

## [0.2.0] — 2026-05-06

### Added
- **Enterprise Security Layer** (`src/security/SecurityGuard.ts`)
  - Secret detection: 20+ regex patterns (AWS, OpenAI, Anthropic, GitHub, Stripe, Slack, HuggingFace, private keys, DB URLs)
  - Prompt injection blocking: system overrides, role hijacks, DAN jailbreaks, `[INST]` tags
  - Prompt poisoning detection: Unicode bidi overrides, zero-width chars, base64/hex obfuscation
  - Sensitive file filtering: 30+ patterns blocked from workspace picker
  - Token budget enforcement with safe word-boundary truncation (default 8,000 tokens)
  - Workspace isolation: path traversal prevention
  - Unsafe tool-call blocking in LLM responses
  - Response sanitization before display
  - Scrubbed audit log (max 500 entries, in-memory, cleared on deactivate)
- **"Universal AI: View Security Audit Log"** command — opens scrubbed event log in VS Code Output
- Production webpack build (`npm run build:prod`) with full tree shaking and minification
- `.vscodeignore` — aggressive exclusion of src/, tests/, node_modules/, CI, dev tools
- `scripts/integrity.js` — SHA-256 checksums for VSIX integrity verification
- `SECURITY.md` — full security policy and privacy disclosure
- `CHANGELOG.md` — this file
- Release CI workflow (`.github/workflows/release.yml`) — 4-stage: validate → build → package → publish

### Changed
- Build system: migrated from `tsc` output to webpack bundle (`dist/extension.js`)
- `vscode:prepublish` now runs `npm run build:prod` (webpack production mode)
- Replaced deprecated `vsce` with `@vscode/vsce ^3.2.0`
- `_handleLoadFiles` now silently filters sensitive files before webview exposure
- `analyzePrompt` in `api.ts` now runs security gate before every HTTP call
- README fully rewritten for Marketplace listing

### Security
- **Hard-blocks** upload of prompts containing secrets (no user override)
- **Modal confirmation** required for high-severity findings before upload
- Response validation strips tool-call payloads and redacts echoed secrets

---

## [0.1.0] — 2026-05-01

### Added
- Initial release
- Sidebar analysis panel with prompt optimization
- Semantic cache integration
- Multi-model routing (GPT-4o, GPT-4o-mini, Claude, Gemini)
- JWT authentication with OS SecretStorage
- Real-time WebSocket event streaming with cursor-based replay
- ROI dashboard (backend-authoritative metrics)
- Workspace file picker with relevance scoring
- VS Code Chat participant (`@universal-ai`)
- Code lens integration (`Ctrl+Shift+O`)
