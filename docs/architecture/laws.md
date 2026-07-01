# Architecture Laws

These laws are immutable. They apply to Browser, Web, and VS Code surfaces without exception.

## Non-Negotiable Ordering

1. Trust > Growth
2. Consistency > Speed
3. Cost Safety > Feature Expansion
4. VS Code Core Reliability > Growth Surfaces

## Core Principles

- The backend is the single source of truth for all decisions that affect prompt quality, cost, scoring, and caching.
- Client surfaces may request actions, display results, and send context, but they may not compute authoritative outcomes.
- Identity is global and shared. Every feature must preserve the statement: We are an intelligence layer across AI tools.
- If a client attempts to compute locally, the request must be rejected rather than accepted with a warning.
- No frontend duplication of backend logic. No exceptions.

## Immutable Backend Ownership

- Prompt optimization is backend-owned.
- ROI calculation is backend-owned.
- Scoring is backend-owned.
- Cache logic is backend-owned.
- Policy admission and rejection are backend-owned.
- Identity validation is backend-enforced.

## Enforcement Standard

- A feature is not complete unless it is aligned to these laws, routed through the backend contract, and reviewable against the identity guard.
- Any surface that cannot comply must be blocked until it can.