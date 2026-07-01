# Data Controls and Compliance

## Retention
- Prompt analyses: default 180 days (configurable by plan).
- Audit logs: minimum 365 days.
- Billing records: minimum 7 years (where required).

## User Rights
- Export endpoint: `GET /user/export`
- Delete endpoint: `DELETE /user/delete`
- Record deletion operation in audit logs.

## Policy Alignment
- Privacy policy must disclose:
  - Stored prompt/content metadata
  - Retention schedule
  - Third-party model providers used
  - Data deletion/export workflows
