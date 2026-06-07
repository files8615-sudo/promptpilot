## Description
Please include a summary of the change and which issue is fixed. Please also include relevant motivation and context.

## Type of change
- [ ] Bug fix (non-breaking change which fixes an issue)
- [ ] New feature (non-breaking change which adds functionality)
- [ ] Breaking change (fix or feature that would cause existing functionality to not work as expected)
- [ ] Database Schema Migration (requires Expand & Contract protocol)

## Governance Checklist:
*Please check all applicable boxes before requesting a review from CODEOWNERS.*

- [ ] **Backward Compatibility:** I have verified this change does not break the `ControlPlane` API contract. If it does, I have updated `sdk/schemas/registry.json` and bumped the semantic version.
- [ ] **Telemetry Verification:** If adding a new feature, I have ensured relevant telemetry is emitted to `ops-core` without blocking the fast-path routing engine.
- [ ] **Rollback Plan:** I have tested this change against the `ops rollback` command to ensure the system can safely revert if anomalous latency spikes occur post-deployment.
- [ ] **Data Residency:** If handling user data, I have verified it respects the `FederationCoordinator` boundaries and does not leak cross-region.
- [ ] **ADR Required:** If this represents a significant architectural shift, I have created a new Architecture Decision Record in `docs/adr/`.
