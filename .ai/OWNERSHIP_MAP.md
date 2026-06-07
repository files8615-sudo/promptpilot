# Monorepo Ownership & Operational Risk

## `services/routing/`
- **Owner**: AI Infrastructure Team
- **Operational Criticality**: TIER 1 (Critical)
- **Deployment Risk**: HIGH. Any bug here breaks inference for all users.
- **AI-Agent Modification Risk**: EXTREME. Do not modify without deep tracing.

## `services/plan_config.py`
- **Owner**: RevOps & Platform Engineering
- **Business Criticality**: TIER 1 (Critical)
- **Deployment Risk**: HIGH. Controls monetization and limits.

## `frontend/`
- **Owner**: UI/UX Team
- **Deployment Risk**: LOW. Stateless React app.
- **Rollback Difficulty**: TRIVIAL. Revert Vercel deployment.

## `extension-vscode/`
- **Owner**: DevTools Team
- **AI-Agent Modification Risk**: MEDIUM. Complex Layered Memory architecture needs careful state management.