/**
 * extension.ts — Entry point
 * ───────────────────────────
 * Pure orchestration: wire services together and hand off to each module.
 * No business logic lives here.
 *
 * Dependency graph (arrows = "depends on"):
 *   extension
 *     ├─ core/ErrorHandler        (process-level catch-all)
 *     ├─ auth/AuthService         (credentials, owns SecretStorage)
 *     ├─ utils/config             (typed settings reader)
 *     ├─ services/ApiService      (HTTP façade)
 *     ├─ transport/EventClient    (WebSocket real-time events)
 *     ├─ auth/JwtRefreshService   (token refresh loop)
 *     ├─ core/StatusBarController (ROI status bar)
 *     ├─ panels/AnalysisPanel     (webview provider)
 *     ├─ providers/CodeLens       (code lens provider)
 *     ├─ commands/CommandRegistry (all commands)
 *     └─ participants/ChatParticipant
 */
import * as vscode from 'vscode';

import { registerErrorHandler }      from './core/ErrorHandler';
import { StatusBarController }       from './core/StatusBarController';
import { AuthService }               from './auth/AuthService';
import { readConfig, onConfigChange } from './utils/config';
import { setAuthTokenProvider, apiService } from './api';
import { setAuthFailureHandler }     from './reliability';
import { jwtRefreshService }         from './jwtRefreshService';
import { eventClient }               from './eventClient';
import { AnalysisPanelProvider }     from './panels/AnalysisPanel';
import { AnalysisCodeLensProvider }  from './providers/AnalysisCodeLens';
import { UniversalAIChatParticipant } from './participants/UniversalAIChat';
import { registerCommands }          from './commands/CommandRegistry';
import { securityGuard }             from './security/SecurityGuard';
import { repositoryIntelligence }    from './pipeline/RepositoryIntelligence';
import { useStore }                  from './store';
import { logStructured }             from './utils/logger';
import type { PlatformEvent }        from './eventClient';
import { degradedMode }             from './degraded/DegradedModeManager';
import { repositoryMemory }          from './pipeline/RepositoryMemory';
import { workspaceIntelligence }     from './pipeline/WorkspaceIntelligence';
import { architectureIntelligence }  from './pipeline/ArchitectureIntelligence';
import { liveTokenMeter }            from './pipeline/LiveTokenMeter';
import { WeeklyDigest }              from './services/WeeklyDigest';
import { taskSuccessMonitor }        from './pipeline/TaskSuccessMonitor';
import { contextLockManager }        from './services/ContextLockManager';
import { autoModeController }        from './services/AutoModeController';

import * as Sentry from '@sentry/node';

// Nullable ref so commands can reach the provider before it's registered
let _analysisProvider: AnalysisPanelProvider | null = null;
const getProvider = (): AnalysisPanelProvider | null => _analysisProvider;

export async function activate(context: vscode.ExtensionContext): Promise<void> {
  logStructured('info', 'extension', 'activating');

  // ── 0. Sentry Initialization ──────────────────────────────────────────────
  if (vscode.env.isTelemetryEnabled) {
    const extensionVersion = context.extension.packageJSON.version || '0.0.0';
    Sentry.init({
      dsn: process.env.SENTRY_DSN, // Configure separate project DSN at build time
      release: extensionVersion,
      tracesSampleRate: 0, // Disable performance tracing initially
      beforeSend(event) {
        // Sanitize sensitive info
        const req = event.request;
        if (req) {
          const headers = req.headers;
          if (headers) {
            const sensitiveHeaders = ['authorization', 'x-api-key', 'cookie', 'set-cookie', 'x-tenant-id'];
            Object.keys(headers).forEach(key => {
              if (sensitiveHeaders.includes(key.toLowerCase())) {
                headers[key] = '[REDACTED]';
              }
            });
          }
          if (req.url) {
            req.url = req.url.replace(/(token|password|secret|key)=[^&]+/gi, '$1=[REDACTED]');
          }
        }
        return event;
      }
    });
  }

  context.subscriptions.push(
    vscode.env.onDidChangeTelemetryEnabled((enabled: boolean) => {
      if (!enabled) {
        void Sentry.close(2000);
      }
    })
  );

  // ── 1. Process-level error catching ──────────────────────────────────────
  context.subscriptions.push(registerErrorHandler());

  // ── 2. Auth service ──────────────────────────────────────────────────────
  // Securely stored in OS SecretStorage using context.secrets.store and context.secrets.get
  const auth = new AuthService(context.secrets);
  context.subscriptions.push(auth);

  // Hydrate token from OS keychain (async, but we await before anything uses it)
  await auth.hydrate();

  // Wire auth token provider into HTTP client
  setAuthTokenProvider(auth.tokenProvider);

  // ── 2b. JWT Refresh Service ───────────────────────────────────────────────
  // Start the background 30s pre-emptive token refresh loop.
  // Without this, tokens expire silently after ~1 hour (Supabase default).
  // The service needs a Supabase client; create a minimal adapter here.
  // If no Supabase credentials are configured (local dev), this degrades
  // gracefully — refresh fails and the loop just logs a warning.
  (() => {
    try {
      // Minimal Supabase-compatible client using the backend's token refresh endpoint.
      // This avoids importing the full Supabase SDK into the extension bundle.
      const refreshEndpoint = `${readConfig().apiBaseUrl}/auth/vscode/refresh`;
      const minimalSupabase = {
        auth: {
          refreshSession: async () => {
            const refreshToken = await auth.getRefreshToken();
            if (!refreshToken) { return { data: null, error: new Error('no_refresh_token') }; }
            const resp = await fetch(refreshEndpoint, {
              method: 'POST',
              headers: { 
                'Content-Type': 'application/json',
                ...auth.getDeviceHeaders(),
              },
              body: JSON.stringify({ refresh_token: refreshToken }),
            });
            if (!resp.ok) {
              return { data: null, error: new Error(`refresh_failed_${resp.status}`) };
            }
            const body = await resp.json() as {
              access_token: string;
              refresh_token: string;
              expires_at?: number;
              expires_in?: number;
            };
            if (body.access_token && body.refresh_token) {
              await auth.signIn(body.access_token, body.refresh_token);
            }
            return {
              data: {
                session: {
                  access_token: body.access_token,
                  refresh_token: body.refresh_token,
                  expires_at: body.expires_at ?? Math.floor(Date.now() / 1000) + (body.expires_in ?? 3600),
                  user: { id: 'local', email: undefined },
                },
              },
              error: null,
            };
          },
        },
      };
      jwtRefreshService.start(minimalSupabase, () => {
        // P0-3 FIX: Use browser OAuth (signIn), not deprecated token-paste (signInWithToken).
        // Token expiry must re-authenticate through the full PKCE flow to maintain
        // proof-of-possession guarantees.
        void vscode.commands.executeCommand('universal-ai.signIn');
      });
      logStructured('info', 'extension', 'jwt refresh service started');
    } catch (err) {
      logStructured('warn', 'extension', 'jwt refresh service failed to start', { error: String(err) });
    }
  })();

  // Wire auth-failure cleanup (401 / session revoked)
  setAuthFailureHandler(async (reason, meta) => {
    logStructured('warn', 'extension', 'auth failure — initiating cleanup', { reason, ...meta });
    await auth.handleAuthFailure(reason ?? 'unknown');
    void vscode.window.showWarningMessage(
      'Your session expired. Sign in again to continue.',
      'Sign In'      // ← now uses browser OAuth (Req 1 P0)
    ).then((choice) => {
      if (choice === 'Sign In') {
        void vscode.commands.executeCommand('universal-ai.signIn');  // was signInWithToken
      }
    });
  });

  // ── 3. Configuration ─────────────────────────────────────────────────────
  const applyConfig = (): void => {
    const cfg = readConfig();
    apiService.setBaseUrl(cfg.apiBaseUrl);
    useStore.getState().setApiBaseUrl(cfg.apiBaseUrl);
    useStore.getState().setFeatureToggles({
      enableSemanticCache: cfg.enableSemanticCache,
      enableFilePicker:    cfg.enableFilePicker,
    });
    useStore.getState().setPricingModel(cfg.pricingModel);
  };

  applyConfig();

  context.subscriptions.push(
    onConfigChange((_cfg) => {
      applyConfig();
      _analysisProvider?.notifySettingsChanged();
    })
  );

  // ── 4. Real-time event stream ─────────────────────────────────────────────
  eventClient.setContext(context);

  // Session revocation → instant logout
  eventClient.on('user.session.revoked', async (_event: PlatformEvent) => {
    logStructured('warn', 'extension', 'session revoked by server');
    await auth.handleAuthFailure('server-revoked');
    vscode.window.showWarningMessage(
      'Your session was revoked. Please sign in again.',
      'Sign In'
    ).then((choice) => {
      if (choice === 'Sign In') {
        // P0-3 FIX: Use browser OAuth (signIn), not deprecated token-paste (signInWithToken).
        // Session revocation by the server must re-authenticate via PKCE — no shortcuts.
        void vscode.commands.executeCommand('universal-ai.signIn');
      }
    });
  });

  // Plan upgrade → fetch new subscription status and update extension seamlessly.
  // The backend fires 'user.plan.upgraded' after a successful Stripe/Razorpay webhook.
  // Handles both canonical and legacy event type names.
  const handlePlanUpgrade = async (event: PlatformEvent): Promise<void> => {
    logStructured('info', 'extension', 'plan upgraded event received', { payload: event.payload });
    try {
      const token = await auth.tokenProvider();
      if (!token) { return; }
      const { apiBaseUrl } = readConfig();
      const resp = await fetch(`${apiBaseUrl}/user/subscription`, {
        headers: { 'Authorization': `Bearer ${token}` },
      });
      if (!resp.ok) {
        logStructured('warn', 'extension', 'failed to fetch subscription after plan upgrade', { status: resp.status });
        return;
      }
      const sub = await resp.json() as {
        plan: string;
        plan_code: string;
        quota_used: number;
        quota_limit: number;
        is_pro: boolean;
      };
      logStructured('info', 'extension', 'subscription refreshed after plan upgrade', sub);

      // Notify webview so it can update Pro feature gating immediately
      _analysisProvider?.notifyPlanChanged(sub);

      const planLabel = sub.is_pro ? sub.plan : 'Free';
      void vscode.window.showInformationMessage(
        `🎉 You're now on the ${planLabel} plan! Pro features are now active in the extension.`,
      );
    } catch (err) {
      logStructured('error', 'extension', 'plan upgrade handler failed', { error: String(err) });
    }
  };

  eventClient.on('user.plan.upgraded', handlePlanUpgrade);
  eventClient.on('plan.upgraded', handlePlanUpgrade);       // legacy event name
  eventClient.on('subscription.updated', handlePlanUpgrade); // future-proof alias

  const { apiBaseUrl } = readConfig();

  // ── Subscription refresh helper (Req 7 P1) ──────────────────────────────
  // Called on: activation, login success, WS reconnect, plan upgrade event.
  // Idempotent — safe to call multiple times; backend uses Redis plan cache.
  const refreshSubscription = async (): Promise<void> => {
    try {
      const token = await auth.tokenProvider();
      if (!token) { return; }  // not authenticated — skip silently
      const resp = await fetch(`${readConfig().apiBaseUrl}/user/subscription`, {
        headers: { 'Authorization': `Bearer ${token}` },
      });
      if (!resp.ok) { return; }
      const sub = await resp.json() as {
        plan: string; plan_code: string; is_pro: boolean;
        quota_used: number; quota_limit: number;
        billing_provider: string | null; next_renewal: string | null;
      };
      _analysisProvider?.notifyPlanChanged(sub);
      logStructured('info', 'extension', 'subscription refreshed', { plan: sub.plan_code });
    } catch { /* fire-and-forget */ }
  };

  // Refresh subscription on activation (Req 7 P1)
  void refreshSubscription();

  // Refresh subscription on WebSocket reconnect (Req 7 P1)
  eventClient.on('ws_connected', async () => {
    logStructured('info', 'extension', 'ws connected — refreshing subscription');
    await refreshSubscription();
  });

  void eventClient.connect(apiBaseUrl, async () => await auth.tokenProvider()).catch((err) => {
    logStructured('error', 'extension', 'event client connect failed', { error: String(err) });
  });

  // ── 5. Status bar ────────────────────────────────────────────────────────
  const statusBarController = new StatusBarController();
  context.subscriptions.push(statusBarController);

  // ── 4b. Degraded mode detection ──────────────────────────────────────────
  // Wire ws_connected / ws_disconnected synthetic events into the state machine
  context.subscriptions.push(
    { dispose: eventClient.onAny((event: PlatformEvent) => {
      if (event.type === 'ws_connected') {
        degradedMode.recordWsConnected();
      } else if (event.type === 'ws_disconnected') {
        degradedMode.recordWsDisconnected(String(event.payload?.reason ?? ''));
      }
    }) }
  );

  context.subscriptions.push(
    degradedMode.onModeChange((evt) => {
      // Notify the webview of mode change
      _analysisProvider?.notifyDegradedMode(evt.current, evt.reason);
      // Update status bar
      updateStatusBar(evt.current, statusBarController);
    })
  );

  // ── 6. Webview provider ──────────────────────────────────────────────────
  _analysisProvider = new AnalysisPanelProvider(context.extensionUri, context);
  context.subscriptions.push(_analysisProvider);
  context.subscriptions.push(
    vscode.window.registerWebviewViewProvider('universal-ai.analysisPanel', _analysisProvider)
  );

  // ── 7. Code lens provider ─────────────────────────────────────────────────
  context.subscriptions.push(
    vscode.languages.registerCodeLensProvider(
      { scheme: 'file', language: '*' },
      new AnalysisCodeLensProvider()
    )
  );

  // ── 8. Commands ──────────────────────────────────────────────────────────
  context.subscriptions.push(
    registerCommands({
      context,
      auth,
      analysisProvider: getProvider,
    })
  );

  // ── 8c. Predictive prefetch — start Wave 1 engines on keystroke pause ────
  // When the developer pauses typing for 500ms, we speculatively run
  // WorkspaceIntelligence, ArchitectureIntelligence, GitIntelligence, and
  // KnowledgeEngine so their results are cached before "Optimize" is clicked.
  // This makes the pipeline feel instant on the first run.
  let _prefetchTimer: ReturnType<typeof setTimeout> | null = null;
  context.subscriptions.push(
    vscode.workspace.onDidChangeTextDocument((e) => {
      if (e.document.uri.scheme !== 'file') { return; }
      if (_prefetchTimer) { clearTimeout(_prefetchTimer); }
      _prefetchTimer = setTimeout(() => {
        const activeFile = vscode.workspace.asRelativePath(e.document.uri);
        void import('./pipeline/PipelineOrchestrator').then(({ prefetchPipeline }) => {
          void prefetchPipeline(activeFile);
        });
      }, 500);
    })
  );

  // ── 8b. VS Code URI Handler (Req 1 & Req 6 P0/P1) ───────────────────────
  // Handles two URI paths:
  //   vscode://<extensionId>/auth?token=...   ← OAuth callback (sign-in)
  //   vscode://<extensionId>/plan-activated   ← post-payment deep-link
  //
  // Security:
  //   - Token is extracted from the URI query param and stored in OS keychain.
  //   - The token was issued by the backend after PKCE verification — not forgeable.
  //   - URI handler validates the token is non-empty before calling signIn().
  //   - 'plan-activated' only refreshes state; it does NOT activate the plan
  //     (webhook + DB are the sole source of truth for plan activation).
  context.subscriptions.push(
    vscode.window.registerUriHandler({
      async handleUri(uri: vscode.Uri): Promise<void> {
        logStructured('info', 'extension', 'URI handler invoked', { path: uri.path });

        if (uri.path === '/auth') {
          // OAuth2 PKCE callback — P0-2 FIX: extract ?code= (OTP), not ?token= (JWT).
          // The OTP is exchanged for a real JWT via POST /auth/vscode/token.
          // The JWT NEVER appears in any URL, log, or redirect header.
          const params = new URLSearchParams(uri.query);
          const otpCode = params.get('code');   // P0-2: one-time opaque code
          const error   = params.get('error');

          if (error) {
            logStructured('warn', 'extension', 'OAuth callback error', { error });
            void vscode.window.showErrorMessage(
              `Sign-in failed: ${error}. Please try again.`,
              'Retry'
            ).then((choice) => {
              if (choice === 'Retry') {
                void vscode.commands.executeCommand('universal-ai.signIn');
              }
            });
            return;
          }

          if (!otpCode) {
            logStructured('error', 'extension', 'URI handler: /auth missing code param');
            void vscode.window.showErrorMessage('Sign-in failed: no code received. Please try again.');
            return;
          }

          // P0-2: Exchange OTP + stored PKCE verifier for JWT via HTTPS POST.
          // JWT is returned in response body and stored in OS SecretStorage.
          try {
            const { apiBaseUrl } = readConfig();
            await auth.exchangeOtpCode(apiBaseUrl, otpCode);
          } catch (exchangeErr) {
            logStructured('error', 'extension', 'OTP exchange failed', { error: String(exchangeErr) });
            void vscode.window.showErrorMessage(
              'Sign-in failed: could not complete PKCE exchange. Please try again.',
              'Retry'
            ).then((choice) => {
              if (choice === 'Retry') { void vscode.commands.executeCommand('universal-ai.signIn'); }
            });
            return;
          }

          // Reconnect WebSocket with the new credentials
          void eventClient.reconnect?.();
          logStructured('info', 'extension', 'OAuth sign-in complete via PKCE OTP exchange — WebSocket reconnecting');

          // Open the panel and refresh subscription (Req 7 P1)
          void vscode.commands.executeCommand('universal-ai.openPanel');
          const refreshSubscription = async (): Promise<void> => {
            try {
              const t = await auth.tokenProvider();
              if (!t) { return; }
              const resp = await fetch(`${readConfig().apiBaseUrl}/user/subscription`, {
                headers: { 'Authorization': `Bearer ${t}` },
              });
              if (!resp.ok) { return; }
              const sub = await resp.json() as { plan: string; plan_code: string; quota_used: number; quota_limit: number; is_pro: boolean; };
              _analysisProvider?.notifyPlanChanged(sub);
            } catch { /* ignore */ }
          };
          void refreshSubscription();

          void vscode.window.showInformationMessage(
            '✅ Signed in successfully! Universal AI is ready.'
          );

        } else if (uri.path === '/plan-activated') {
          // Post-payment deep-link (Req 6 P1)
          // The plan was already activated by the backend webhook.
          // We just open the panel and refresh subscription state.
          logStructured('info', 'extension', 'plan-activated URI — refreshing subscription');
          void vscode.commands.executeCommand('universal-ai.openPanel');

          const token = await auth.tokenProvider();
          if (token) {
            try {
              const resp = await fetch(`${readConfig().apiBaseUrl}/user/subscription`, {
                headers: { 'Authorization': `Bearer ${token}` },
              });
              if (resp.ok) {
                const sub = await resp.json() as {
                  plan: string; plan_code: string; is_pro: boolean;
                  quota_used: number; quota_limit: number;
                  billing_provider: string | null; next_renewal: string | null;
                };
                _analysisProvider?.notifyPlanChanged(sub);
                void vscode.window.showInformationMessage(
                  `🎉 You're now on the ${sub.plan} plan! All features are active.`
                );
              }
            } catch { /* ignore */ }
          }
        }
      },
    })
  );

  // ── 9. Chat participant ───────────────────────────────────────────────────
  const chatParticipant = new UniversalAIChatParticipant(context);
  context.subscriptions.push(chatParticipant);

  // ── 10. Repository Intelligence DB & Symbol Graph ────────────────────────
  await repositoryIntelligence.initialize(context);

  // ── 11. Repository Memory (persist architecture, business rules, hot modules)
  await repositoryMemory.init(context);

  // ── 12. Workspace Intelligence (one-time topology scan) ───────────────────
  void workspaceIntelligence.analyze();

  // ── 13. Architecture Intelligence (one-time pattern detection) ───────────
  void architectureIntelligence.analyze();

  // ── 14. Live Token Meter (status-bar real-time token counter) ─────────────
  context.subscriptions.push({ dispose: () => liveTokenMeter.dispose() });

  // ── 15. Phase 1: Weekly Digest (Monday morning AI Efficiency report) ──────
  const weeklyDigest = new WeeklyDigest(context);
  weeklyDigest.start();
  context.subscriptions.push(weeklyDigest);

  // ── 16. Phase 2: AI Context Lock ───────────────────────────────────────────
  contextLockManager.activate(context);

  // ── 17. Phase 2: Auto Mode Controller ──────────────────────────────────────
  autoModeController.activate(context);

  logStructured('info', 'extension', 'activated');
  vscode.window.showInformationMessage(
    'Universal AI Extension ready. Press Ctrl+Shift+O to optimize selection.'
  );
}

export async function deactivate(): Promise<void> {
  // VS Code disposes context.subscriptions automatically.
  // We only need to handle things not in subscriptions:
  eventClient.disconnect();
  eventClient.clearHandlers();   // Not optional — method always exists
  jwtRefreshService.stop();

  // Phase 1: cancel all in-flight task success watchers
  taskSuccessMonitor.disposeAll();

  // Phase 2: dispose context lock watcher
  contextLockManager.dispose();

  // Phase 2: dispose auto mode (stops clipboard poll)
  autoModeController.dispose();

  securityGuard.clearAuditLog();
  useStore.getState().setJwtToken(null);
  useStore.getState().reset();

  await Sentry.close(2000);

  logStructured('info', 'extension', 'deactivated');
}

function updateStatusBar(mode: string, controller: StatusBarController): void {
  // Map the string emitted by DegradedModeManager to the typed ConnectivityMode enum
  // and delegate to StatusBarController.setConnectivityMode.
  const validModes = ['ONLINE', 'DEGRADED', 'OFFLINE', 'RECOVERING'] as const;
  type CM = typeof validModes[number];
  const cm: CM = validModes.includes(mode as CM) ? (mode as CM) : 'DEGRADED';
  controller.setConnectivityMode(cm);
}
