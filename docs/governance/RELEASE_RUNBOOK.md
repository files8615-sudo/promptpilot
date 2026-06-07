# Release Governance Runbook

**Goal:** Ensure 100% stability and zero regression for all Tier-1 Enterprise customers during version upgrades.

## Pre-Release Checklist (T-Minus 24 Hours)

### 1. Code Freeze & Security Audit
- [ ] Master branch is locked to new feature PRs.
- [ ] Automated SAST/DAST security sweeps are completed. Zero High/Critical findings allowed.
- [ ] Dependency lock files (`requirements.txt`, `package-lock.json`) are audited for upstream supply-chain vulnerabilities.

### 2. Contract Testing
- [ ] Ensure the OpenAPI snapshot tests pass (`pytest tests/contract/`).
- [ ] Verify no undocumented breaking changes to the `ControlPlane` API.

### 3. SRE Game Day Verification
- [ ] SRE team must execute `prompt-intel ops chaos --staging` and generate a clean `game_day_execution.md` report proving auto-failover and rollback mechanisms are intact.

## Release Execution

### 1. Canary Deployment (T-Zero)
- [ ] Deploy the new version to the `canary` cluster.
- [ ] Route 5% of non-enterprise traffic to the canary.
- [ ] Monitor the Golden Signals Dashboard for 60 minutes.
  - *Abort if p95 Latency > 15ms or 5xx Rate > 0.00%.*

### 2. Global Rollout
- [ ] If canary is clean, execute `prompt-intel ops deploy --global`.
- [ ] SRE remains on high alert in the War Room for 2 hours post-deployment.

## Post-Release
- [ ] Generate and sign the Cryptographic Trust Attestations for the new release hash.
- [ ] Publish the versioned Release Notes and notify Enterprise Customer Success managers.
