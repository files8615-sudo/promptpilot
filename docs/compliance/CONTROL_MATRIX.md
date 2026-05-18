# Audit Control & Evidence Matrix

This matrix maps internal controls to required audit evidence, ensuring the platform is continuously prepared for SOC 2 Type II and ISO 27001 external audits.

| Control ID | Description | Frameworks | Implementation Detail | Required Audit Evidence | Collection Freq. |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **CTRL-01: Logical Access** | Production access is restricted via SSO/MFA. | SOC2: CC6.1 <br> ISO: A.5.15 | Cloud environments strictly utilize OIDC and RBAC. | Screenshot of IdP configurations enforcing MFA. List of active users vs. terminated employees. | Quarterly |
| **CTRL-02: User Access Reviews** | Access to sensitive systems is reviewed periodically. | SOC2: CC6.2 <br> ISO: A.5.18 | Managers review direct reports' access to AWS/GCP and GitHub. | Signed ticketing records showing Q1/Q2/Q3/Q4 UAR completion. | Quarterly |
| **CTRL-03: Change Management** | All code changes are tracked, reviewed, and tested. | SOC2: CC8.1 <br> ISO: A.8.32 | GitHub branch protection rules require 1+ approvals and passing CI actions. | Screenshots of GitHub Branch Protection settings. Sample of 5 merged PRs showing approval trails. | Continuous |
| **CTRL-04: Vulnerability Scanning** | Platform is scanned for vulnerabilities prior to release. | SOC2: CC7.1 <br> ISO: A.8.8 | SAST (Semgrep) and SCA (Dependabot) run on every PR. | CI/CD run logs showing successful execution of security scans. | Continuous |
| **CTRL-05: Encryption in Transit** | Data is encrypted over public networks. | SOC2: CC6.7 <br> ISO: A.8.24 | Cloudflare/AWS ALBs terminate TLS 1.3. WSS used for WebSockets. | SSL Labs report showing A+ rating. ALB configuration screenshots. | Annual |
| **CTRL-06: Encryption at Rest** | Sensitive data is encrypted on disk. | SOC2: CC6.7 <br> ISO: A.8.24 | RDS Postgres instances use AES-256 EBS volume encryption. | AWS/GCP console screenshots showing "Encryption: Enabled" on databases. | Annual |
| **CTRL-07: Incident Response** | Incidents are tracked, resolved, and analyzed. | SOC2: CC7.4 <br> ISO: A.5.24 | PagerDuty routes alerts; Postmortems are written for P1/P2 events. | Export of Incident Tickets. Sample of one completed RCA/Postmortem document. | Per Incident |
| **CTRL-08: Data Deletion / Privacy** | User data is deleted upon request (GDPR). | SOC2: P1.2 <br> ISO: A.5.12 | `delete_user_account` executes hard deletes and anonymizes UGC. | Code snippet of `database/service.py` deletion logic. Log of successful deletion API calls. | Annual |
| **CTRL-09: System Backups** | Production databases are backed up and restorable. | SOC2: A1.2 <br> ISO: A.8.13 | Automated snapshots via managed DB provider; retained 30 days. | DB Snapshot configuration screenshots. Evidence ticket of annual restoration test. | Annual |
