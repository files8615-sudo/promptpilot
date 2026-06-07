# VS Code Extension Architecture Blueprint

## Purpose
Increase developer adoption by bringing Orchestrator routing intelligence directly into the IDE. Prevent misconfigured routes from ever reaching production.

## Core Features

### 1. Local Replay & Debugger
- **Context Action**: Right-click any prompt string in code -> "Test in Orchestrator"
- **Behavior**: Executes a simulated route against the production config (via API) and displays the expected EQS score, predicted provider, and estimated cost in an inline tooltip.

### 2. Config Validation (Linter)
- Validates `orchestrator.yaml` or JSON routing configurations.
- Detects unreachable logic (e.g., "This fallback rule will never fire because the primary rule captures 100% of traffic").

### 3. Live Budget Warnings
- Real-time inline decorations. If a developer hardcodes a routing rule to an expensive model (e.g., `model="gpt-4"`, instead of `model="auto"`), the extension underlines it in yellow:
  *Warning: Forcing this model bypasses cost optimization and may trigger tenant budget caps faster.*

## Implementation Stack
- VS Code Extension API (TypeScript)
- Language Server Protocol (LSP) for YAML/JSON validation
- Authenticates via Developer API Key (persisted in VS Code secure storage)
