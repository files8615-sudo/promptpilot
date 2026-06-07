# Enforcement Rules

These rules operationalize the architecture laws and identity layer.

## Backend-Only Enforcement

- Prompt optimization must be computed only by the backend.
- ROI calculation must be computed only by the backend.
- Scoring must be computed only by the backend.
- Cache logic must be computed only by the backend.
- Clients may submit context and display results, but they may not derive authoritative values.
- If a client attempts to compute locally, the request must be rejected.

## Rejection Logic

- Return a structured contract violation when a client tries to compute locally.
- Use a clear code such as `CLIENT_SIDE_COMPUTATION_BLOCKED`.
- Include surface, operation, and remediation in every rejection.
- Do not downgrade local computation attempts to warnings or silent fallbacks.

## Validation Checklist For Every Feature

- Does the feature keep the backend as the single source of truth?
- Does the feature avoid duplicating any optimization, scoring, ROI, or cache logic in the client?
- Does the feature preserve the identity statement: We are an intelligence layer across AI tools?
- Does the feature reject local computation attempts?
- Does the feature keep VS Code core reliability above growth-surface expansion when tradeoffs appear?

## Copy Enforcement Rules

- Copy must present the product as an intelligence layer across AI tools.
- Copy must not imply that Browser, Web, or VS Code is an independent decision engine.
- Copy must not promise local computation as a user-visible capability.
- Copy must not contradict the backend ownership model.

## PR Review Checklist

- Verify that the change does not move any authoritative decision into the frontend.
- Verify that all optimization, scoring, ROI, and cache paths are backend-owned.
- Verify that the identity statement remains intact in product copy and implementation.
- Verify that the change includes an explicit rejection path for local computation.
- Verify that no exception was introduced to the no-duplication rule.

## Operational Rule

- If a change cannot pass these checks, it does not ship.