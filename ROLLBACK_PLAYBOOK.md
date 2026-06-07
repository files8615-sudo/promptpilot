# Rollback Playbook

## Trigger conditions
- Elevated 5xx error rate after deploy.
- Critical auth/analysis path failure.
- Data integrity issues.

## Immediate actions
1. Freeze new deployments.
2. Roll traffic back to previous stable release.
3. Validate health and key user journeys.

## Database rollback
- If schema change is backward-compatible, keep schema and roll app only.
- If schema is breaking, run `alembic downgrade -1` only after impact assessment.

## Communication
- Post incident update to team channel within 15 minutes.
- Open incident timeline document.
- Share RCA and corrective actions after recovery.
