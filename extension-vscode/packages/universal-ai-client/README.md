# @universal-ai/client

Shared client library for Universal AI: HTTP API client, types, and lightweight hooks.

Purpose: extract core backend logic so other clients (VS Code extension, web UI, browser extension) can share the same API surface.

This package exposes `createClient({ baseUrl, tokenProvider, notifyAuthFailure, security })`.

Next steps:
- Add unit tests mirroring the extension's API contract
- Publish to npm or an internal registry
- Replace in-extension imports with the packaged client and create adapters for `vscode.SecretStorage` and `globalState`
