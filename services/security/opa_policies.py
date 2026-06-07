"""
OPA Rego Policies — AI SaaS Platform
Evaluated via OPA sidecar or standalone OPA server.

Usage:
  POST http://opa-sidecar:8181/v1/data/ai_saas/authz/allow
  Body: {"input": {"user": {...}, "resource": {...}, "action": "..."}}

Policy modules:
  - ai_saas/authz     — main authz entry point
  - ai_saas/user      — user-level rules (plan, quota, wallet)
  - ai_saas/routing   — routing tier access control
  - ai_saas/admin     — admin operations
  - ai_saas/audit     — audit log enrichment
"""

# ── File: policies/ai_saas/authz.rego ──────────────────────────────────────
AUTHZ_REGO = r"""
package ai_saas.authz

import future.keywords.if
import future.keywords.in

# Default deny
default allow := false
default deny_reason := "unauthorized"

# Allow if any positive rule fires
allow if { user_allowed }
allow if { service_allowed }
allow if { admin_allowed }

deny_reason := msg if {
  not allow
  msg := _compute_reason
}

_compute_reason := "plan_quota_exceeded" if {
  not user_quota_ok
}
_compute_reason := "insufficient_wallet_balance" if {
  user_quota_ok
  not wallet_sufficient
}
_compute_reason := "tier_not_allowed" if {
  user_quota_ok
  wallet_sufficient
  not tier_allowed
}
_compute_reason := "risk_score_too_high" if {
  risk_blocked
}
_compute_reason := "unauthorized" if {
  not user_quota_ok
  not wallet_sufficient
  not tier_allowed
}

# ── User rules ───────────────────────────────────────────────────────────────

user_allowed if {
  input.user.authenticated == true
  user_quota_ok
  wallet_sufficient
  tier_allowed
  not risk_blocked
}

user_quota_ok if {
  input.user.plan in ["pro", "pro_plus", "team", "enterprise"]
  input.user.monthly_messages < data.quotas[input.user.plan].messages_per_month
}
user_quota_ok if {
  input.user.plan == "free"
  input.user.monthly_messages < 100
}

wallet_sufficient if {
  to_number(input.user.wallet_balance) >= to_number(input.resource.estimated_cost_energy)
}
wallet_sufficient if {
  # Waive check for zero-cost operations (health checks, reads)
  input.resource.estimated_cost_energy == 0
}

tier_allowed if {
  input.resource.tier == "cheap"
}
tier_allowed if {
  input.resource.tier == "mid"
  input.user.plan in ["pro", "pro_plus", "team", "enterprise"]
}
tier_allowed if {
  input.resource.tier == "high"
  input.user.plan in ["pro_plus", "team", "enterprise"]
}

risk_blocked if {
  to_number(input.user.risk_score) >= 0.80
}

# ── Service-to-service rules ─────────────────────────────────────────────────

service_allowed if {
  input.service.authenticated == true
  valid_spiffe_id
  service_action_permitted
}

valid_spiffe_id if {
  startswith(input.service.spiffe_id, "spiffe://ai-saas.prod/ns/ai-saas/sa/")
}

service_action_permitted if {
  input.service.name == "api-service"
  input.action in ["inference.create", "billing.read", "routing.read"]
}
service_action_permitted if {
  input.service.name == "payment-worker"
  input.action in ["wallet.debit", "wallet.credit", "invoice.create"]
}
service_action_permitted if {
  input.service.name == "worker-service"
  input.action in ["inference.create", "cache.write", "usage.record"]
}

# ── Admin rules ──────────────────────────────────────────────────────────────

admin_allowed if {
  input.user.role == "admin"
  input.user.authenticated == true
  valid_admin_mfa
  input.action in data.admin_actions
}

valid_admin_mfa if {
  input.user.mfa_verified == true
  now := time.now_ns() / 1000000000
  input.user.mfa_verified_at > now - 3600   # MFA must be < 1h old
}
"""

# ── File: policies/ai_saas/routing_authz.rego ─────────────────────────────
ROUTING_AUTHZ_REGO = r"""
package ai_saas.routing_authz

import future.keywords.if
import future.keywords.in

# Maximum spend per request per plan (USD)
cost_ceiling := {
  "free":       0.0002,
  "pro":        0.005,
  "pro_plus":   0.015,
  "team":       0.030,
  "enterprise": 0.100,
}

# Allowed model tiers per plan
allowed_tiers := {
  "free":       {"cheap"},
  "pro":        {"cheap", "mid"},
  "pro_plus":   {"cheap", "mid", "high"},
  "team":       {"cheap", "mid", "high"},
  "enterprise": {"cheap", "mid", "high"},
}

default allow_routing := false

allow_routing if {
  plan := input.user.plan
  tier := input.routing.tier
  tier in allowed_tiers[plan]
  input.routing.estimated_cost_usd <= cost_ceiling[plan]
  not cost_spike
}

cost_spike if {
  # Request cost > 3× user's recent average — block as anomaly
  input.routing.estimated_cost_usd > input.user.avg_cost_last_30d * 3
  input.user.avg_cost_last_30d > 0
}

# Enforce margin floor — deny if margin would drop below 35%
margin_ok if {
  rev  := to_number(input.user.monthly_revenue_usd)
  cost := to_number(input.user.monthly_spend_usd) + to_number(input.routing.estimated_cost_usd)
  rev > 0
  (rev - cost) / rev * 100 >= 35
}
margin_ok if {
  input.user.monthly_revenue_usd == 0   # internal / test
}
"""

# ── File: policies/ai_saas/data.json (seed data) ──────────────────────────
SEED_DATA = {
  "quotas": {
    "free":       {"messages_per_month": 100,  "reasoning_per_month": 0,  "agent_runs": 0},
    "pro":        {"messages_per_month": 1500, "reasoning_per_month": 35, "agent_runs": 12},
    "pro_plus":   {"messages_per_month": 5000, "reasoning_per_month": 100,"agent_runs": 40},
    "team":       {"messages_per_month": 20000,"reasoning_per_month": 500,"agent_runs": 200},
    "enterprise": {"messages_per_month": -1,   "reasoning_per_month": -1, "agent_runs": -1},
  },
  "admin_actions": [
    "user.suspend", "user.reinstate", "wallet.force_credit",
    "plan.change", "secret.rotate", "audit.export",
    "provider.disable", "circuit_breaker.reset",
  ]
}

# ── File: policies/ai_saas/webhook_authz.rego ─────────────────────────────
WEBHOOK_AUTHZ_REGO = r"""
package ai_saas.webhook_authz

import future.keywords.if
import future.keywords.in

default allow := false

# Razorpay webhooks
allow if {
  input.gateway == "razorpay"
  valid_razorpay_signature
  not replay
}

# Stripe webhooks
allow if {
  input.gateway == "stripe"
  valid_stripe_signature
  not replay
}

valid_razorpay_signature if {
  # Signature validated by webhook_verifier.py before reaching OPA
  input.signature_verified == true
}

valid_stripe_signature if {
  input.signature_verified == true
  # Stripe webhooks have 5-minute timestamp tolerance
  now := time.now_ns() / 1000000000
  delta := now - input.stripe_timestamp
  delta >= 0
  delta <= 300
}

replay if {
  input.event_id in data.processed_webhook_ids
}
"""

if __name__ == "__main__":
    # Print all Rego policies to stdout for piping to OPA
    import json, sys
    policies = {
        "authz.rego":          AUTHZ_REGO,
        "routing_authz.rego":  ROUTING_AUTHZ_REGO,
        "webhook_authz.rego":  WEBHOOK_AUTHZ_REGO,
    }
    for name, rego in policies.items():
        print(f"\n# === {name} ===")
        print(rego)
    print("\n# === data.json ===")
    print(json.dumps(SEED_DATA, indent=2))
