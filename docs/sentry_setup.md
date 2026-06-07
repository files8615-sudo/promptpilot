# Sentry Integration Setup Guide

This guide explains how to properly set up Sentry for error tracking and observability on both the FastAPI backend and the React frontend.

---

## 1. Create a Sentry Project on Sentry.io

### Backend (Python/FastAPI) Project
1. Log in to [sentry.io](https://sentry.io/).
2. Navigate to **Projects** → **Create Project**.
3. Choose **Python** (or **FastAPI**) as the platform.
4. Name the project (e.g., `promptpilot-backend`).
5. Choose your Team and click **Create Project**.
6. Under **Configure SDK**, copy the `DSN` (Data Source Name). It will look like:
   `https://<key>@o<org-id>.ingest.sentry.io/<project-id>`

### Frontend (React/Vite) Project
1. Navigate to **Projects** → **Create Project**.
2. Choose **React** as the platform.
3. Name the project (e.g., `promptpilot-frontend`).
4. Choose your Team and click **Create Project**.
5. Copy the frontend DSN.

---

## 2. Environment Configuration

### Backend Setup
Configure your `.env.production` (or `.env.local` for local testing) with the backend DSN and other variables:
```env
# Sentry Config
SENTRY_DSN=https://your_sentry_key@o12345.ingest.sentry.io/1234567
SENTRY_TRACES_SAMPLE_RATE=0.1
APP_VERSION=1.0.0
ENV=production
```

### Frontend Setup
Configure your `frontend/.env.production` (or `frontend/.env.local` for local testing) with the frontend variables:
```env
# Sentry Config
VITE_SENTRY_DSN=https://your_sentry_key@o12345.ingest.sentry.io/1234568
VITE_SENTRY_TRACES_SAMPLE_RATE=0.1
VITE_APP_VERSION=1.0.0
```

---

## 3. Build-Time Sourcemaps (Vite Plugin)

To see unminified TypeScript/React stack traces on Sentry, you need to configure Sentry's Vite plugin to upload sourcemaps on build.

1. Generate an Auth Token on Sentry:
   - Go to **Settings** → **Developer Settings** → **Create New Token**.
   - Ensure the token has the `project:write` and `org:read` scopes.
2. In your CI/CD pipeline or local build environment, set these environment variables:
   ```env
   SENTRY_AUTH_TOKEN=sntryu_your_auth_token_here
   SENTRY_ORG=your-sentry-organization-slug
   SENTRY_PROJECT=promptpilot-frontend
   ```
   
3. During `npm run build`, Vite will build the assets and automatically upload the generated sourcemaps to Sentry.

---

## 4. Advanced Production Configurations

The integration implements several production-grade safeguards to protect PII, track versions, and reduce noise.

### A. Release Version Tracking
- **Backend:** Configured via `release=os.getenv("APP_VERSION", "0.0.0")` in Sentry SDK. Ensure `APP_VERSION` is set in the container or host environment.
- **Frontend:** Configured via `release=import.meta.env.VITE_APP_VERSION` in Sentry React SDK. Ensure `VITE_APP_VERSION` is populated at build time.

### B. Environment Tagging
- **Backend:** Tied to `environment=os.getenv("ENV", "development")` to isolate production, staging, and development exceptions.
- **Frontend:** Tied to `environment=import.meta.env.MODE` (e.g. `production`, `staging`, `development`).

### C. Sensitive Data Protection (PII Scrubbing)
Both the backend and frontend run interceptors before sending events to redact keys, passwords, and tokens:
- **Headers Redacted:** `Authorization`, `X-API-Key`, `Cookie`, `Set-Cookie`, `X-Tenant-ID`.
- **Request Payloads & Query Params Scrubbed:** Any field containing `password`, `secret`, `token`, `key`, or `credential` is automatically masked to `[REDACTED]`.

### D. Health Check Filters (Backend)
To avoid polluting trace quotas and logs with automated monitoring pings:
- **Exceptions:** Noisy exceptions like `HealthCheckError` are ignored by Sentry.
- **Performance Transactions:** Performance monitoring pings to `/health`, `/ops/health`, or `/api/observability/health-check` are filtered out using Sentry's `before_send_transaction` handler.

---

## 5. Production Safeguards (Fail-Fast)

The application enforces `SENTRY_DSN` configuration in `production` and `staging` environments.
- If `SENTRY_DSN` is missing, empty, or set to a placeholder, the backend application will raise a `RuntimeError` during startup and refuse to boot.
- This prevents telemetry blackouts in live production environments.

---

## 6. Verifying the Integration

### Test Backend Telemetry
To verify that the backend is successfully sending exceptions to Sentry:
1. Ensure `SENTRY_DSN` is set and `ENV=production` or `TEST_MODE=true` to enable initialization.
2. You can trigger a test exception by hitting an endpoint or adding a temporary debug route:
   ```python
   @app.get("/api/debug-sentry")
   async def trigger_error():
       division_by_zero = 1 / 0
   ```
3. Check your Sentry backend project dashboard. You should see a `ZeroDivisionError` logged.

### Test Frontend Telemetry
To verify frontend error boundary reporting:
1. Trigger a React rendering error or throw a manual exception from a component:
   ```javascript
   throw new Error("Sentry Test Error from React");
   ```
2. Open Sentry React project dashboard to verify the exception, browser specs, and breadcrumbs are present.
