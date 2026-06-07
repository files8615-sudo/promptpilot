# 🚀 Enterprise AI SaaS: Go-Live Procedure & Checklist

**Target Date:** [Insert Date]
**Environment:** Production (Multi-Region: `us-east-1`, `eu-west-1`)
**Objective:** Execute a zero-downtime cutover to the hardened enterprise billing and zero-trust infrastructure.

## Phase 1: Pre-Flight Verification (T-4 Hours)
- [ ] **Infrastructure Integrity**
  - [ ] Verify `api-service` and `worker-service` HPA min/max targets are set to production values (Min: 10, Max: 100).
  - [ ] Validate Istio `STRICT` mTLS is enforced across the mesh (`istioctl authn tls-check`).
  - [ ] Confirm SPIRE agent DaemonSet is `100% Ready` across all nodes.
  - [ ] Ensure `default-deny-all` NetworkPolicy is active in the `ai-saas` namespace.
- [ ] **Data & Ledger Integrity**
  - [ ] Run `sre_recovery.py --action reconcile-ledger` to confirm zero financial drift.
  - [ ] Confirm PostgreSQL Patroni cluster indicates `healthy` with 1 Leader and 2 Replicas per region.
  - [ ] Validate Redis Streams consumer groups (`billing_group`) show 0 lag.
- [ ] **Security & Compliance**
  - [ ] Confirm Kyverno SBOM & Sigstore policies are set to `Enforce` mode.
  - [ ] Validate Falco eBPF agents are actively streaming to the SIEM.
  - [ ] Check Vault Agent Injector status for dynamic PostgreSQL credentials.

## Phase 2: Deployment & Cutover (T-0)
- [ ] **1. Deploy Base Infrastructure**
  - [ ] Execute `kubectl apply -k k8s/overlays/prod-us-east`
  - [ ] Execute `kubectl apply -k k8s/overlays/prod-eu-west`
- [ ] **2. Canary Rollout (Argo Rollouts)**
  - [ ] Monitor Argo Rollout UI / CLI: `kubectl argo rollouts watch api-service`
  - [ ] Wait for 5% traffic shift pause.
  - [ ] Promote to 20%. Ensure Prometheus `success-rate` AnalysisTemplate passes (Target: >99.9%).
  - [ ] Promote to 100%.
- [ ] **3. Webhook Cutover**
  - [ ] Update Stripe / Razorpay Production Webhook endpoints to point to the new Istio External Gateway.
  - [ ] Send test webhooks from gateway dashboards; verify `200 OK` and Idempotency logs.

## Phase 3: Post-Launch Validation (T+1 Hour)
- [ ] Run `pytest tests/launch/smoke_tests.py` to validate end-to-end critical paths.
- [ ] Confirm 0 `StuckReservationsAccumulating` alerts in Grafana.
- [ ] Verify Cross-Region routing via Route53 Health Checks.
- [ ] Verify OPA Gatekeeper constraint violations are 0.

## 🚨 Emergency Abort Trigger
If any of the following occur during Phase 2 or 3, immediately execute the rollback plan:
- Error rate exceeds 1% for > 2 minutes.
- Webhooks return `4xx/5xx` from the payment gateways.
- Wallet double-spends or Ledger Reconciliation mismatches detected by SRE Bot.

**Execution:** `bash scripts/rollback.sh prod-us-east`
