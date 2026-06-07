# Service Level Agreement (SLA)

The Orchestrator Platform is committed to providing enterprise-grade reliability. This Service Level Agreement outlines our uptime guarantees and the financial credits available should we fail to meet them.

## 1. Uptime Commitment
We guarantee a **99.9% Monthly Uptime Percentage** for the core routing API (defined as the ability to accept an incoming payload and successfully dispatch it to an available LLM provider).

*Note: Uptime guarantees apply to the Orchestrator's internal routing engine and gateway. Outages caused exclusively by third-party LLM providers (e.g., a global OpenAI outage) where no fallback provider is configured by the Customer are excluded from our downtime calculations.*

## 2. SLA Credits
If the Monthly Uptime Percentage falls below 99.9%, the Customer is eligible for the following Service Credits:

| Monthly Uptime Percentage | Service Credit Applied |
|---------------------------|------------------------|
| < 99.9% but >= 99.0%      | 10% of monthly bill    |
| < 99.0% but >= 95.0%      | 25% of monthly bill    |
| < 95.0%                   | 100% of monthly bill   |

## 3. Incident Response Times
For Enterprise Tier customers, we commit to the following initial response times:
- **Severity 1 (Critical Outage):** < 15 minutes (24/7/365)
- **Severity 2 (Degraded Performance):** < 1 hour (24/7/365)
- **Severity 3 (General Inquiry):** < 12 business hours

## 4. Maintenance Windows
Scheduled maintenance will be communicated at least 7 days in advance and will not exceed 2 hours per month. We employ zero-downtime deployment strategies (blue-green deployments) for all standard platform updates; therefore, scheduled maintenance rarely impacts the routing API.
