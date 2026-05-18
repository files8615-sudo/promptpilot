# Incident Response Runbook

**Scope:** Prompt Intelligence Platform
**Last Updated:** 2026-05-18

## 1. Preparation & Alerting Matrix
Alerts route through PagerDuty based on severity levels configured in Prometheus/Alertmanager.
- **P1 (Critical):** API Error Rate > 5% OR Queue Wait P95 > 30s. Page on-call immediately.
- **P2 (High):** DB Replica Lag > 10s OR Auth Failure Spike > 50/min. Slack #incident-triage.
- **P3 (Warning):** Cache Hit Rate drops < 30%. Slack #alerts-low.

## 2. Escalation Workflow
1. **Acknowledge Alert:** Primary On-call within 5 minutes.
2. **Initial Triage:** Check `dashboards/observability/platform_monitoring.json`.
3. **Escalate (if needed):** If blast radius > 10% of users, page the Platform Lead.
4. **Communicate:** Open incident in Slack (`/incident open`) and post to StatusPage if user-facing.

## 3. Containment Procedures

### Scenario: DDoS or Spikes in Auth Failures (401/403)
- **Containment:** 
  1. Identify IP/Tenant source in Loki via `security_events_total` trace tags.
  2. Block IP at WAF/Ingress level.
  3. Force Token Rotation if credential stuffing is detected.

### Scenario: Database Connection Pool Exhaustion / High Latency
- **Containment:**
  1. Trigger "Fail-Open" mode for the Cache nodes (Fallback to in-memory limits).
  2. Temporarily throttle non-essential queues (e.g., `background-analytics-queue`) to 0 workers.
  3. Kill long-running analytical queries via `pg_stat_activity`.

### Scenario: Background Worker Queue Backup
- **Containment:**
  1. Auto-scale worker pods in K8s (HPA).
  2. Verify `REDIS_QUEUE_URL` health and memory exhaustion.
  3. Pause incoming bulk-batch processing API endpoints via feature-flags to shed load.

## 4. Recovery
- Monitor P95 latency dropping back to baseline (< 500ms).
- Confirm Queue Depth returns to zero/baseline levels.
- Remove WAF blocks/throttles if the threat is mitigated.
- Close the incident channel and StatusPage.

## 5. Postmortem & Root Cause Analysis (RCA)
Within 48 hours of any P1/P2 incident, the lead responder must file an RCA using the *5-Whys* method:
1. **Timeline of events** (Detection to Resolution).
2. **Root Cause** (Code bug, infrastructure failure, bad config).
3. **What went well?** (Did circuit breakers work?).
4. **What failed?** (Did observability metrics miss the leading indicator?).
5. **Action Items** (Jira tickets to prevent recurrence).
