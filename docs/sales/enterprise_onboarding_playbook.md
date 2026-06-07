# Enterprise Onboarding Playbook (4-Week Plan)

This playbook outlines the standard operating procedure for the Customer Success team to onboard Fortune 500 clients, ensuring a smooth transition from contract signature to full production rollout.

## Week 1: Foundation & Security Review
**Objective:** Clear IT procurement and establish platform basics.
- **Day 1:** Kickoff call with executive sponsors. Deliver the SOC2 report, Architecture Diagrams, and DPA.
- **Day 3:** Configure SSO (Okta/Entra ID) and provision admin accounts for the core IT team.
- **Day 5:** Conduct the "Budget Governance" workshop. Set up initial organizational budget caps, throttling thresholds, and billing alerts.

## Week 2: Integration & Sandbox Testing
**Objective:** Developer onboarding and non-production testing.
- **Day 1:** Distribute SDKs and Quickstart guides to the primary development teams.
- **Day 2:** Generate API keys (restricted to staging environments).
- **Day 4:** Teams execute initial test routes. Verify telemetry is flowing into the Admin Console.
- **Day 5:** Review the VS Code Extension workflow to ensure developers understand inline budget warnings.

## Week 3: Routing Strategy & Optimization
**Objective:** Configure the Expected Quality Score (EQS) and caching.
- **Day 1:** Define the fallback hierarchy (e.g., GPT-4o primary -> Claude 3.5 Sonnet secondary).
- **Day 3:** Tune the semantic cache threshold based on the client's specific data domain (e.g., strict matching for finance, looser matching for internal HR bots).
- **Day 5:** Setup custom Routing Policies to handle edge cases (e.g., forcing specific models for highly sensitive workloads).

## Week 4: Production Go-Live
**Objective:** Shift live traffic and prove ROI.
- **Day 1:** Promote API keys to production. Begin 10% shadow traffic.
- **Day 2:** Verify zero latency degradation and correct PII scrubbing in the telemetry warehouse.
- **Day 3:** Shift to 100% production traffic.
- **Day 5:** Generate the first "ROI Visibility Report" showing immediate savings from caching and EQS downgrades. Present to executive sponsors.
