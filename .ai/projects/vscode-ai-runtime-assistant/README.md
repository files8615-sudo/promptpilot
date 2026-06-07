# VS Code AI Runtime Assistant

This folder is the focused product workspace for the VS Code wedge.

## Goal
Build a commercial MVP that helps developers optimize prompts inside VS Code, show measurable ROI, and detect secret leakage before sending prompts to the backend.

## MVP Scope
- Optimize selected text in the editor.
- Show token savings and compression report.
- Compare original and optimized prompts.
- Detect secret leakage before upload.
- Save reusable prompt snippets locally.
- Use simple auth with VS Code SecretStorage.

## Explicitly Out of Scope for MVP
- Billing and subscriptions.
- Multi-tenant dashboards.
- SSO.
- Semantic cache clusters.
- Multi-provider routing.
- Advanced telemetry.

## Primary Success Metrics
- Average token reduction percentage.
- Time to first useful result.
- Accepted optimization rate.
- Secret leak blocks prevented.

## Build Order
1. Wire the command that optimizes a selection.
2. Show the ROI panel with compression report.
3. Add secret detection and fallback heuristics.
4. Add snippet storage and accept/copy/insert actions.
5. Polish the UX for pilot users.
