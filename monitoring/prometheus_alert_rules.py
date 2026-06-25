"""
Prometheus Alert Rules — AgentPrompt SaaS
==========================================

OBS-1 FIX: Missing critical alert rules added.

Alert categories:
  - AI Cost:    budget burn, provider rate-limits, routing failures
  - Billing:    payment double-spend protection, webhook delays
  - Ledger:     wallet drift, reservation leaks
  - SLO:        latency, error rate, availability
  - Security:   HMAC failures, burst request anomalies

Deploy:
  1. Place this file in your Prometheus rules directory.
  2. Add to prometheus.yml:
       rule_files:
         - /etc/prometheus/rules/agentprompt_alerts.yml
  3. Reload Prometheus: curl -X POST http://localhost:9090/-/reload

Each alert includes:
  - severity: page | ticket | warning
  - runbook_url: link to runbook
  - team: who owns it
"""

ALERT_RULES_YAML = """
groups:

  # ────────────────────────────────────────────────────────────────────────
  # AI Cost Guardrails
  # ────────────────────────────────────────────────────────────────────────
  - name: ai_cost
    rules:

      - alert: AICostBudgetBurn80pct
        expr: |
          (
            sum by (user_id) (llm_cost_total_usd)
            / on(user_id) llm_monthly_budget_usd
          ) >= 0.80
        for: 5m
        labels:
          severity: ticket
          team: platform
        annotations:
          summary: "AI cost budget >80% consumed for user {{ $labels.user_id }}"
          description: |
            User {{ $labels.user_id }} has consumed {{ $value | humanizePercentage }}
            of their monthly LLM budget. At this burn rate the budget will be
            exhausted before month end.
          runbook_url: https://wiki.internal/runbooks/ai-cost-budget-burn

      - alert: AICostBudgetExhausted
        expr: |
          (
            sum by (user_id) (llm_cost_total_usd)
            / on(user_id) llm_monthly_budget_usd
          ) >= 1.0
        for: 1m
        labels:
          severity: page
          team: platform
        annotations:
          summary: "AI cost budget EXHAUSTED for user {{ $labels.user_id }}"
          description: |
            User {{ $labels.user_id }} has hit 100% of their LLM budget.
            All premium-tier routing should now be blocked. Verify guardrail enforcement.
          runbook_url: https://wiki.internal/runbooks/ai-cost-exhausted

      - alert: AIProviderRateLimitSpike
        expr: |
          sum by (provider) (
            rate(llm_provider_errors_total{error_type="rate_limit"}[5m])
          ) > 5
        for: 3m
        labels:
          severity: ticket
          team: platform
        annotations:
          summary: "Provider {{ $labels.provider }} rate-limit errors spiking"
          description: |
            {{ $labels.provider }} is returning rate-limit errors at
            {{ $value | humanize }}/s. The circuit breaker should trip in ~60s.
            Check if TPM budget is being over-allocated (ROUTE-5).
          runbook_url: https://wiki.internal/runbooks/provider-rate-limit

      - alert: AIRoutingFallbackRate
        expr: |
          rate(llm_routing_fallbacks_total[10m])
          / rate(llm_routing_decisions_total[10m]) > 0.15
        for: 5m
        labels:
          severity: ticket
          team: platform
        annotations:
          summary: "LLM routing fallback rate exceeds 15%"
          description: |
            {{ $value | humanizePercentage }} of routing decisions are falling
            back to a secondary provider. Primary provider(s) may be degraded.
          runbook_url: https://wiki.internal/runbooks/routing-fallback

      - alert: SemanticCacheHitRateDropped
        expr: |
          rate(semantic_cache_hits_total[30m])
          / (rate(semantic_cache_hits_total[30m]) + rate(semantic_cache_misses_total[30m]))
          < 0.20
        for: 15m
        labels:
          severity: warning
          team: platform
        annotations:
          summary: "Semantic cache hit rate below 20%"
          description: |
            Cache hit rate is {{ $value | humanizePercentage }}. If this is not
            due to new traffic patterns, check for cache poisoning (AI-COST-3)
            or key rotation events.
          runbook_url: https://wiki.internal/runbooks/semantic-cache-hitrate

  # ────────────────────────────────────────────────────────────────────────
  # Billing & Payment Integrity
  # ────────────────────────────────────────────────────────────────────────
  - name: billing
    rules:

      - alert: WebhookProcessingDelay
        expr: |
          histogram_quantile(0.95,
            rate(webhook_processing_duration_seconds_bucket[10m])
          ) > 30
        for: 5m
        labels:
          severity: ticket
          team: billing
        annotations:
          summary: "Webhook processing p95 > 30s"
          description: |
            Payment webhooks (Stripe/Razorpay) are taking more than 30s at p95.
            Delayed webhook processing risks duplicate delivery retries, which
            could cause double-credit if idempotency is not enforced (PAY-2).
          runbook_url: https://wiki.internal/runbooks/webhook-delay

      - alert: DuplicatePaymentIDDetected
        expr: |
          rate(payment_duplicate_idempotency_total[5m]) > 0
        for: 1m
        labels:
          severity: ticket
          team: billing
        annotations:
          summary: "Duplicate payment IDs detected"
          description: |
            The idempotency guard in confirm_payment() has blocked
            {{ $value | humanize }}/s duplicate payment inserts. This indicates
            gateway retry storms. Verify the UNIQUE constraint on
            financial_ledger.provider_payment_id is enforced at DB level.
          runbook_url: https://wiki.internal/runbooks/duplicate-payment

      - alert: RefundCrossOrgAttempt
        expr: |
          rate(billing_cross_org_refund_blocked_total[5m]) > 0
        for: 1m
        labels:
          severity: page
          team: security
        annotations:
          summary: "Cross-org refund attempt blocked (BILLING-1)"
          description: |
            An admin attempted to refund a payment belonging to a different
            organisation. This may indicate an IDOR attack or misconfigured
            admin account. Investigate immediately.
          runbook_url: https://wiki.internal/runbooks/cross-org-refund

  # ────────────────────────────────────────────────────────────────────────
  # Energy Ledger & Wallet Integrity
  # ────────────────────────────────────────────────────────────────────────
  - name: ledger
    rules:

      - alert: WalletBalanceDriftHigh
        expr: |
          abs(wallet_reconciliation_delta_points) > 50
        for: 2m
        labels:
          severity: ticket
          team: platform
        annotations:
          summary: "Wallet balance drift > 50 points for user {{ $labels.user_id }}"
          description: |
            Reconciliation detected a drift of {{ $value }} points between
            cached_balance and the authoritative ledger SUM for
            user {{ $labels.user_id }}. This usually indicates a reservation
            that was not finalized/expired cleanly (LEDGER-1/2).
          runbook_url: https://wiki.internal/runbooks/wallet-drift

      - alert: StaleReservationLeak
        expr: |
          sum by (user_id) (
            energy_reservation_age_seconds{status="active"}
          ) > 7200
        for: 5m
        labels:
          severity: ticket
          team: platform
        annotations:
          summary: "Active energy reservation older than 2h for user {{ $labels.user_id }}"
          description: |
            A reservation has been in 'active' state for >2h without being
            finalized or expired. This leaks available_balance. Check the
            reservation expiry background task (LEDGER-6).
          runbook_url: https://wiki.internal/runbooks/stale-reservation

      - alert: NegativeAvailableBalance
        expr: |
          wallet_available_balance_points < -10
        for: 2m
        labels:
          severity: page
          team: platform
        annotations:
          summary: "Negative available balance for user {{ $labels.user_id }}"
          description: |
            wallet_available_balance_points = {{ $value }} for
            user {{ $labels.user_id }}. This should never be negative.
            Possible cause: race between reconcile() and an active reservation
            (LEDGER-4). Run reconcile immediately.
          runbook_url: https://wiki.internal/runbooks/negative-balance

  # ────────────────────────────────────────────────────────────────────────
  # SLO — Availability, Latency, Error Rate
  # ────────────────────────────────────────────────────────────────────────
  - name: slo
    rules:

      - alert: APIErrorRateHigh
        expr: |
          sum(rate(http_requests_total{status_code=~"5.."}[5m]))
          / sum(rate(http_requests_total[5m])) > 0.01
        for: 3m
        labels:
          severity: ticket
          team: platform
        annotations:
          summary: "API error rate > 1%"
          description: |
            HTTP 5xx error rate is {{ $value | humanizePercentage }}.
            SLO target is <1% over 5m.
          runbook_url: https://wiki.internal/runbooks/error-rate

      - alert: StreamingLatencyP99High
        expr: |
          histogram_quantile(0.99,
            rate(streaming_first_token_latency_seconds_bucket[10m])
          ) > 8
        for: 5m
        labels:
          severity: ticket
          team: platform
        annotations:
          summary: "Streaming first-token latency p99 > 8s"
          description: |
            99th percentile time-to-first-token is {{ $value }}s.
            Users experience this as a frozen response box.
          runbook_url: https://wiki.internal/runbooks/streaming-latency

      - alert: QueueDepthSpiking
        expr: |
          job_queue_depth > 500
        for: 3m
        labels:
          severity: ticket
          team: platform
        annotations:
          summary: "Job queue depth > 500"
          description: |
            The background job queue has {{ $value }} pending items.
            This may indicate worker starvation or a processing loop.
          runbook_url: https://wiki.internal/runbooks/queue-depth

  # ────────────────────────────────────────────────────────────────────────
  # Security
  # ────────────────────────────────────────────────────────────────────────
  - name: security
    rules:

      - alert: WebhookHMACFailureSpike
        expr: |
          rate(webhook_hmac_failures_total[5m]) > 2
        for: 2m
        labels:
          severity: page
          team: security
        annotations:
          summary: "Webhook HMAC signature failures spiking"
          description: |
            {{ $value | humanize }}/s webhook requests are failing HMAC
            validation. This could indicate a replay attack or secret rotation
            mismatch. Rotate WEBHOOK_SECRET immediately if attack suspected.
          runbook_url: https://wiki.internal/runbooks/webhook-hmac-failure

      - alert: BurstRequestAnomalyDetected
        expr: |
          rate(anomaly_detected_total{type="burst_request"}[5m]) > 0
        for: 1m
        labels:
          severity: ticket
          team: security
        annotations:
          summary: "Burst request anomaly detected"
          description: |
            The anomaly detection system has flagged a burst request pattern
            for user {{ $labels.user_id }}. Check for model routing abuse
            (AI-COST-2) or prompt injection (AI-3).
          runbook_url: https://wiki.internal/runbooks/burst-request

      - alert: OpenRedirectAttempt
        expr: |
          rate(payment_open_redirect_blocked_total[5m]) > 0
        for: 1m
        labels:
          severity: ticket
          team: security
        annotations:
          summary: "Open redirect attempt blocked in payment flow"
          description: |
            A request to the /payments/checkout or /payments/portal endpoint
            was blocked because return_url/success_url pointed to an external
            domain not in ALLOWED_ORIGINS (HIGH-1/HIGH-3).
          runbook_url: https://wiki.internal/runbooks/open-redirect
"""

if __name__ == "__main__":
    import os
    rules_dir = os.getenv("PROMETHEUS_RULES_DIR", "/etc/prometheus/rules")
    out_path = os.path.join(rules_dir, "agentprompt_alerts.yml")
    print(ALERT_RULES_YAML)
    print(f"\\n# To deploy, write the above YAML to: {out_path}")
