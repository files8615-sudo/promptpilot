# Deployment Runbook

## Environments
- `dev`: local and feature validation.
- `staging`: release candidate validation.
- `prod`: customer traffic.

## Pre-deploy
1. Set production secrets (`SECRET_KEY`, `DATABASE_URL`, API keys, `SENTRY_DSN`).
2. Run migrations: `alembic upgrade head`.
3. Ensure CI pipeline passes.

## Deploy
1. Build images for API and frontend.
2. Deploy to staging.
3. Run smoke tests:
   - `GET /health`
   - auth register/login
   - analyze prompt
   - feedback submit
4. Promote to production (rolling or blue-green).

## Post-deploy checks
- Error rate below baseline.
- P95 latency within SLO.
- Dashboard and alerts healthy.

## Backups
- Daily automated DB backups.
- Weekly restore drill in staging.

## Webhook Rotation Runbook
For zero-downtime rotation of the Razorpay Webhook Secret:
1. Generate the new secret (`NEW_SECRET`).
2. Move the currently active `RAZORPAY_WEBHOOK_SECRET` to `RAZORPAY_WEBHOOK_SECRET_PREVIOUS`.
3. Set `RAZORPAY_WEBHOOK_SECRET=NEW_SECRET` and restart the application.
4. Update the webhook secret in the provider dashboard (Stripe/Razorpay) to the `NEW_SECRET`.
5. Monitor telemetry metrics:
   - Ensure `webhook_verify_total{secret_version="active_secret"}` hits dominate.
   - Wait for `webhook_verify_total{secret_version="previous_secret"}` to drop to 0.
   - If `webhook_verify_failure_total` spikes over 5%, investigate immediately (possible alert).
6. Once previous_secret hits = 0, retire the previous_secret by removing `RAZORPAY_WEBHOOK_SECRET_PREVIOUS` and restarting.
