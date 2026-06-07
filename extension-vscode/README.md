# Universal AI — Token-Optimized Code Assistant

> **Reduce LLM costs by up to 70% without sacrificing quality.**
> Built for enterprise developers who ship production AI systems.

[![VS Code Marketplace](https://img.shields.io/visual-studio-marketplace/v/universal-ai-extension?label=Marketplace&logo=visual-studio-code)](https://marketplace.visualstudio.com/items?itemName=universal-ai-extension)
[![CI](https://github.com/your-org/agent-prompt/actions/workflows/ci.yml/badge.svg)](https://github.com/your-org/agent-prompt/actions)
[![Security](https://github.com/your-org/agent-prompt/actions/workflows/security.yml/badge.svg)](https://github.com/your-org/agent-prompt/actions)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

---

## What it does

Universal AI intercepts every prompt before it reaches an LLM and applies a multi-stage optimization pipeline:

| Stage | What happens |
|---|---|
| **Security gate** | Secrets, injections, and sensitive files are blocked before upload |
| **Semantic cache check** | If a near-identical prompt was run recently, returns instantly (cosine ≥ 0.95) |
| **Complexity classifier** | Selects the cheapest model capable of answering your prompt correctly |
| **Context pruner** | Strips non-essential tokens from workspace files |
| **Token optimizer** | Re-writes your prompt for density without changing intent |

The optimized prompt is then dispatched to your backend. The result comes back alongside an **ROI report** showing exactly how much was saved.

---

## Features

- **🔐 Enterprise Security Layer** — Secret detection (AWS, OpenAI, GitHub, Stripe …), prompt injection blocking, sensitive file filtering, zero-leakage audit log
- **💰 Real-Time ROI Dashboard** — Backend-authoritative cost savings, token compression %, retries avoided
- **⚡ Semantic Cache** — Vector-based deduplication with configurable similarity threshold
- **🤖 Smart Model Routing** — Automatic tier selection (GPT-4o, GPT-4o-mini, Claude, Gemini)
- **📁 Context-Aware File Picker** — Workspace files ranked by relevance; sensitive files never shown
- **🧑‍💻 Chat Participant** — `@universal-ai` in VS Code Chat with full workspace context
- **🔑 OS Keychain Auth** — Tokens stored in OS SecretStorage (Keychain / Windows Credential Manager / libsecret), never plain text
- **🌐 Real-Time Events** — WebSocket stream for live session stats and cross-client session revocation

---

## Installation

### From Marketplace
Search **"Universal AI"** in the VS Code Extensions panel, or:
```
ext install universal-ai-extension
```

### From VSIX (offline / enterprise)
```bash
code --install-extension universal-ai-extension-0.2.0.vsix
```
Verify the file integrity before installing:
```bash
sha256sum universal-ai-extension-0.2.0.vsix
# compare against checksums.sha256.txt in the GitHub Release
```

---

## Quick Start

1. Open the **Universal AI** sidebar panel (Activity Bar → 🤖 icon)
2. Run **"Universal AI: Sign In With Token"** from the Command Palette
3. Enter a prompt in the panel and click **Analyze & Optimize**
4. Or select code in the editor and press `Ctrl+Shift+O` / `Cmd+Shift+O`

---

## Configuration

All settings are under `universal-ai.*` in VS Code Settings (`Ctrl+,`):

| Setting | Default | Description |
|---|---|---|
| `apiBaseUrl` | `http://127.0.0.1:8000` | Backend API URL (supports `https://` for remote) |
| `enableSemanticCache` | `true` | Check server-side cache before LLM calls |
| `enableFilePicker` | `true` | Show workspace file context picker |
| `pricingModel` | `gpt-4o` | Model for cost calculation (matches your actual spend) |

---

## Commands

| Command | Shortcut | Description |
|---|---|---|
| Universal AI: Optimize Selection | `Ctrl+Shift+O` | Optimize selected text |
| Universal AI: Open Analysis Panel | — | Open sidebar |
| Universal AI: Sign In With Token | — | Store API token securely |
| Universal AI: Sign Out | — | Clear stored credentials |
| Universal AI: Open Settings | — | Jump to extension settings |
| Universal AI: View Security Audit Log | — | Inspect scrubbed security events |

---

## Workspace Trust

This extension respects VS Code [Workspace Trust](https://code.visualstudio.com/docs/editor/workspace-trust):

| Mode | Behaviour |
|---|---|
| **Trusted** | Full functionality — file picker, context analysis, optimization |
| **Untrusted** | Manual text analysis only — no workspace file access, no automatic uploads |

The extension **never** reads files from an untrusted workspace automatically.

---

## Security & Privacy

See [SECURITY.md](SECURITY.md) for the full security policy.

**Key guarantees:**
- Credentials stored in OS SecretStorage — never written to disk in plain text
- Prompts scanned for 20+ secret patterns before every upload
- Sensitive files (`.env`, `*.pem`, `id_rsa*`, etc.) are silently blocked from the file picker
- Prompt injection and jailbreak patterns are detected and blocked
- All LLM responses are sanitized before display (no tool-call passthrough)
- Audit log is scrubbed — raw secrets are never logged

---

## Development

```bash
git clone https://github.com/your-org/agent-prompt
cd extension-vscode

npm ci                    # reproducible install
npm run typecheck         # TypeScript type gate
npm run lint              # ESLint
npm run test              # Vitest unit tests
npm run build             # webpack dev build → dist/
npm run build:prod        # webpack production build (minified, tree-shaken)
npm run package           # build:prod + vsce package → .vsix
npm run integrity         # SHA-256 checksums for dist/ and .vsix
npm run validate          # full pre-release gate (typecheck + lint + test + package)
```

### Release
Push a semver tag to trigger the release pipeline:
```bash
git tag v0.3.0
git push origin v0.3.0
```
The CI workflow will build, validate, scan the VSIX, create a GitHub Release, and publish to the Marketplace.

---

## License

MIT — see [LICENSE](../LICENSE)
