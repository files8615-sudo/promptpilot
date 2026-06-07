# Agent Prompt: Build the VS Code AI Runtime Assistant

You are working inside the `Agent_Promte` repository.

## Mission
Create a focused VS Code extension MVP that helps developers optimize prompts in-editor, measures token savings, and blocks obvious secret leaks before requests are sent to the backend.

## Product Boundary
Treat `extension-vscode/` as the commercial wedge.
Do not expand the MVP into dashboard, billing, SSO, tenant management, semantic cache clusters, or multi-provider orchestration.

## Required Outcomes
- Optimize selected editor text.
- Call the existing backend prompt analysis endpoint.
- Display `compression_report` clearly.
- Compare original and optimized output.
- Store tokens and settings securely in VS Code SecretStorage.
- Provide a fallback heuristic optimizer when the backend is unavailable.

## Reuse Existing Repo Assets
- Use the current FastAPI backend as the analysis service.
- Reuse extension patterns from `extension-vscode/`.
- Reuse prompt optimization and ROI concepts already present in the repo.

## Implementation Priorities
1. Command to optimize selected code or prompt text.
2. Results panel with token savings and copy/insert actions.
3. Secret detection before sending.
4. Local snippet library.
5. Pilot-ready onboarding and UX polish.

## Constraints
- Keep the first release small and sellable.
- Prefer simple, reliable workflows over infrastructure-heavy solutions.
- Optimize for measurable ROI and fast developer feedback.

## Definition of Done
- The extension runs locally.
- The optimization flow works end to end.
- The user can see token savings and accept the optimized result.
- The MVP stays narrowly scoped to developers in VS Code.
