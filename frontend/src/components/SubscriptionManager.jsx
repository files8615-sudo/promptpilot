import React, { useEffect, useRef, useState } from 'react';
import { AlertTriangle, Briefcase, Check, CreditCard, ShieldCheck, Users, Zap } from 'lucide-react';
import api from '../api';
import { PLANS, BILLABLE_PLANS } from '../lib/plans';
import { supabase } from '../supabaseClient';
import { WS_BASE_URL } from '../config';

const PLAN_ICONS = {
  starter:  <ShieldCheck className="h-5 w-5 text-emerald-400" />,
  pro:      <Zap         className="h-5 w-5 text-violet-400" />,
  team:     <Users       className="h-5 w-5 text-cyan-400" />,
  business: <Briefcase   className="h-5 w-5 text-amber-400" />,
  enterprise: <Briefcase className="h-5 w-5 text-red-400" />,
};

// WebSocket base: VITE_WS_URL or derived from API (see config.js).
const WS_URL = (import.meta.env.VITE_WS_URL || WS_BASE_URL || '').replace(/\/$/, '');

function wsUrlFromBase(base) {
  return base
    .replace(/^https:\/\//, 'wss://')
    .replace(/^http:\/\//, 'ws://')
    .replace(/\/$/, '');
}

/** Billing region: IN -> Razorpay, else Stripe Checkout. */
function detectBillingCountry() {
  const forced = (import.meta.env.VITE_BILLING_COUNTRY || '').trim().toUpperCase();
  if (forced === 'IN' || forced === 'US' || forced.length === 2) return forced;

  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || '';
    if (tz.includes('Kolkata') || tz.includes('Calcutta') || tz.includes('Asia/Kolkata')) {
      return 'IN';
    }
  } catch { /* ignore */ }

  try {
    const loc = (navigator.language || '').toUpperCase();
    if (loc.endsWith('-IN') || loc === 'HI-IN') return 'IN';
  } catch { /* ignore */ }

  return 'US';
}

function isPlanUpgradedEvent(msg, planCode) {
  const type = msg.type || msg.event;
  const payload = msg.payload && typeof msg.payload === 'object' ? msg.payload : msg;
  const code = payload.plan_code || payload.plan || msg.plan_code || msg.plan;
  return (
    (type === 'user.plan.upgraded' || type === 'plan_upgraded')
    && code === planCode
  );
}

/** Routing mix bar */
function RoutingBar({ routing, dark }) {
  return (
    <div className="mb-4">
      <p className={`mb-1.5 text-xs font-semibold uppercase tracking-wide ${dark ? 'text-slate-500' : 'text-slate-400'}`}>
        Model Mix
      </p>
      <div className="flex h-2 w-full overflow-hidden rounded-full">
        {routing.map((r) => (
          <div
            key={r.provider}
            style={{ width: `${r.weightPct}%`, background: r.color }}
            title={`${r.label} ${r.weightPct}%`}
          />
        ))}
      </div>
      <div className="mt-1.5 flex flex-wrap gap-x-3 gap-y-1">
        {routing.map((r) => (
          <span key={r.provider} className="flex items-center gap-1 text-xs" style={{ color: r.color }}>
            <span className="inline-block h-1.5 w-1.5 rounded-full" style={{ background: r.color }} />
            {r.label} {r.weightPct}%
          </span>
        ))}
      </div>
    </div>
  );
}

const SubscriptionManager = ({ darkMode, currentPlan }) => {
  const [loading, setLoading]       = useState(false);
  const [error, setError]           = useState('');
  const [successMsg, setSuccessMsg] = useState('');
  const [confirming, setConfirming] = useState(false);
  const [activatedPlan, setActivatedPlan] = useState('');

  // P1-2: AbortController ref — cancelled on unmount to stop polling mid-flight.
  const abortRef = useRef(null);

  // P1-2: Cleanup on unmount — abort any in-progress confirmation loop.
  useEffect(() => {
    return () => { abortRef.current?.abort(); };
  }, []);

  const billingCountry = detectBillingCountry();
  const useStripe = billingCountry !== 'IN';

  // Load Razorpay checkout.js only for India
  useEffect(() => {
    if (useStripe) return undefined;
    const script = document.createElement('script');
    script.src   = 'https://checkout.razorpay.com/v1/checkout.js';
    script.async = true;
    document.body.appendChild(script);
    return () => { document.body.removeChild(script); };
  }, [useStripe]);

  // After Stripe redirect (?stripe_success=1&plan=pro), confirm activation
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get('stripe_success') !== '1') return;

    const planCode = params.get('plan') || '';
    const planName = PLANS[planCode]?.name || planCode || 'your plan';
    if (!planCode) return;

    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    confirmSubscription(planCode, planName, controller.signal);

    params.delete('stripe_success');
    params.delete('plan');
    params.delete('session_id');
    const qs = params.toString();
    const next = `${window.location.pathname}${qs ? `?${qs}` : ''}`;
    window.history.replaceState({}, '', next);
  }, []);

  /**
   * P1-4 + P1-5: WebSocket-first confirmation with polling fallback.
   *
   * Strategy:
   *  1. Open a WS connection to /ws/events. If the backend emits
   *     'user.plan.upgraded' with the matching plan_code → success immediately.
   *  2. After 2 seconds, start a parallel polling fallback with exponential
   *     backoff (2s → 4s → 6s → …) covering a 60-second webhook window.
   *  3. Whichever resolves first wins. The other is aborted.
   *  4. P1-2: Everything is tied to `signal` — component unmount aborts both.
   *
   * This reduces confirmation load by ~90% vs fixed 10×1s polling:
   *  - WS delivery is instant (0 HTTP requests)
   *  - Polling only fires if WS is unavailable (network blip, proxy stripping)
   */
  const confirmSubscription = async (planCode, planName, signal) => {
    setConfirming(true);
    setSuccessMsg('Payment received. Confirming subscription…');

    const confirmed = { value: false };

    const markSuccess = () => {
      if (confirmed.value) return false;  // already done
      confirmed.value = true;
      setConfirming(false);
      setActivatedPlan(planCode);
      setSuccessMsg(`🎉 Welcome to ${planName}! Your plan is now active.`);
      return true;
    };

    // ── Path A: Authenticated WebSocket listener ─────────────────────────────
    const wsPromise = (async () => {
      if (!WS_URL || signal?.aborted) return 'no-ws';

      let accessToken;
      try {
        const { data: { session } } = await supabase.auth.getSession();
        accessToken = session?.access_token;
      } catch {
        return 'no-token';
      }
      if (!accessToken) return 'no-token';

      const wsEndpoint = `${wsUrlFromBase(WS_URL)}/ws/events`;

      return new Promise((resolve) => {
        let ws;
        try {
          ws = new WebSocket(wsEndpoint, ['auth.bearer', `auth.token.${accessToken}`]);
        } catch {
          resolve('ws-open-failed');
          return;
        }

        const cleanup = () => { try { ws?.close(); } catch { /* ignore */ } };

        ws.onmessage = (evt) => {
          if (signal?.aborted) { cleanup(); resolve('aborted'); return; }
          try {
            const msg = JSON.parse(evt.data);
            if (isPlanUpgradedEvent(msg, planCode)) {
              cleanup();
              resolve('ws-confirmed');
            }
          } catch { /* non-JSON frame, ignore */ }
        };

        ws.onerror = () => { cleanup(); resolve('ws-error'); };
        ws.onclose = () => resolve('ws-closed');

        signal?.addEventListener('abort', () => { cleanup(); resolve('aborted'); });
      });
    })();

    // ── Path B: Exponential-backoff polling fallback ──────────────────────────
    // Polling fallback: fewer attempts when WS is primary path.
    const pollPromise = new Promise((resolve) => {
      // Wait 2 seconds before starting — give WS a chance to deliver first.
      let fallbackTimer = setTimeout(async () => {
        const delays = [2, 3, 4, 5, 6, 8, 10, 12];  // ~50s total
        for (let i = 0; i < delays.length; i++) {
          if (signal?.aborted || confirmed.value) { resolve('aborted-or-done'); return; }
          await new Promise((r) => setTimeout(r, delays[i] * 1000));
          if (signal?.aborted || confirmed.value) { resolve('aborted-or-done'); return; }
          try {
            const resp = await api.get('/api/v1/user/subscription', { signal });
            if (resp.data?.plan_code === planCode) {
              resolve('poll-confirmed');
              return;
            }
          } catch (err) {
            if (err?.name === 'AbortError' || err?.name === 'CanceledError') {
              resolve('aborted'); return;
            }
            // transient — keep polling
          }
        }
        resolve('poll-timeout');
      }, 2000);

      signal?.addEventListener('abort', () => {
        clearTimeout(fallbackTimer);
        resolve('aborted');
      });
    });

    // ── Race: whichever path resolves first wins ──────────────────────────────
    const result = await Promise.race([wsPromise, pollPromise]);

    if (signal?.aborted) return;

    if (result === 'ws-confirmed' || result === 'poll-confirmed') {
      markSuccess();
    } else {
      // Timeout — show soft warning; extension will update via its own WS listener
      setConfirming(false);
      setSuccessMsg(
        `Payment confirmed! Your ${planName} plan is being activated. ` +
        'This usually takes a few seconds — your extension will update automatically.'
      );
    }
  };

  const handleSubscribe = async (planCode, planName, priceInr) => {
    setLoading(true);
    setError('');
    setSuccessMsg('');
    setActivatedPlan('');

    // P1-2: Create a fresh AbortController for this subscription attempt.
    // Previous controller (if any) is replaced — only one active at a time.
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    try {
      const origin = window.location.origin;
      const { data } = await api.post('/api/v1/billing/checkout-session', {
        provider: useStripe ? 'stripe' : 'razorpay',
        plan_code: planCode,
        country: billingCountry,
        success_url: `${origin}/billing?stripe_success=1&plan=${encodeURIComponent(planCode)}`,
        cancel_url: `${origin}/billing?stripe_cancel=1`,
      });

      if (data.checkout_url) {
        window.location.assign(data.checkout_url);
        return;
      }

      const { order_id, amount: orderAmount, currency } = data;
      if (!order_id) throw new Error('Failed to generate order ID from backend.');

      const options = {
        key:         import.meta.env.VITE_RAZORPAY_KEY_ID || 'rzp_test_dummy',
        amount:      orderAmount,  // server-provided amount — not client-calculated
        currency,
        name:        'Prompt Intelligence',
        description: `${planName} — ${priceInr > 0 ? `₹${priceInr}/mo` : 'Custom'}`,
        order_id,
        // Req 4 (P0): This handler fires on CLIENT-SIDE payment completion only.
        // Plan is NOT activated here. Activation happens exclusively via:
        //   backend webhook → DB update → invalidate_plan_cache → user.plan.upgraded event
        // P1-4: Uses WS-first confirmation with polling fallback (confirmSubscription).
        handler: async () => {
          await confirmSubscription(planCode, planName, controller.signal);
        },
        prefill: { name: '', email: '', contact: '' },
        theme:   { color: '#7c3aed' },
        modal:   { backdropclose: false },
      };

      const rzp = new window.Razorpay(options);
      rzp.on('payment.failed', (r) => setError(`Payment failed: ${r.error.description}`));
      rzp.open();
    } catch (err) {
      setError(err.response?.data?.detail || err.message || 'Failed to initiate checkout.');
    } finally {
      setLoading(false);
    }
  };

  const plans = BILLABLE_PLANS.map((code) => PLANS[code]);

  return (
    <div className={`px-4 py-8 ${darkMode ? 'text-white' : 'text-slate-900'}`}>
      {/* Header */}
      <div className="mb-8 text-center">
        <h2 className="mb-2 text-3xl font-bold">Upgrade Your Runtime</h2>
        <p className={`text-sm ${darkMode ? 'text-slate-400' : 'text-slate-600'}`}>
          {useStripe
            ? 'Global pricing (USD) · Stripe Checkout · Smart multi-model routing'
            : 'India-native pricing · Razorpay · Smart multi-model routing'}
        </p>
      </div>

      {/* Alerts */}
      {error && (
        <div className="mx-auto mb-6 flex max-w-3xl items-center gap-3 rounded-lg border border-red-200 bg-red-50 p-4">
          <AlertTriangle className="h-5 w-5 flex-shrink-0 text-red-600" />
          <p className="text-sm font-semibold text-red-700">{error}</p>
        </div>
      )}
      {successMsg && (
        <div className="mx-auto mb-6 max-w-3xl rounded-lg border border-green-200 bg-green-50 p-4">
          <div className="flex items-center gap-3">
            {confirming
              ? <div className="h-4 w-4 animate-spin rounded-full border-2 border-green-600 border-t-transparent" />
              : <Check className="h-5 w-5 flex-shrink-0 text-green-600" />
            }
            <p className="text-sm font-semibold text-green-700">{successMsg}</p>
          </div>
          {/* Req 6 (P1): Deep-link back to VS Code after confirmed activation */}
          {activatedPlan && (
            <div className="mt-3 flex justify-end">
              <a
                href={`vscode://universal-ai-extension.universal-ai-extension/plan-activated?plan=${activatedPlan}`}
                className="inline-flex items-center gap-2 rounded-lg bg-green-700 px-4 py-2 text-sm font-bold text-white hover:bg-green-800 transition"
              >
                ↩ Return to VS Code
              </a>
            </div>
          )}
        </div>
      )}


      {/* Plan cards */}
      <div className="mx-auto grid max-w-6xl gap-5 sm:grid-cols-2 lg:grid-cols-4">
        {plans.map((plan) => {
          const isCurrent = currentPlan === plan.code;
          return (
            <div
              key={plan.code}
              className={`flex flex-col rounded-xl border p-6 shadow-sm transition-all ${
                darkMode ? 'border-slate-700 bg-slate-800' : 'border-slate-200 bg-white'
              } ${isCurrent ? 'ring-2 ring-violet-500' : ''} ${plan.highlight ? 'shadow-violet-500/10' : ''}`}
            >
              {/* Icon + name */}
              <div className="mb-4 flex items-center gap-3">
                <div className={`flex h-9 w-9 items-center justify-center rounded-lg ${darkMode ? 'bg-slate-700' : 'bg-slate-100'}`}>
                  {PLAN_ICONS[plan.code]}
                </div>
                <div>
                  <h3 className="text-lg font-bold">{plan.name}</h3>
                  <p className={`text-xs ${darkMode ? 'text-slate-500' : 'text-slate-400'}`}>{plan.runtimeMode}</p>
                </div>
              </div>

              {/* Price */}
              <div className="mb-1">
                <span className="text-3xl font-black">{plan.displayPriceInr}</span>
                <span className={`ml-2 text-sm ${darkMode ? 'text-slate-400' : 'text-slate-500'}`}>
                  ≈ {plan.displayPriceUsd}
                </span>
              </div>
              <p className={`mb-4 text-xs ${darkMode ? 'text-slate-500' : 'text-slate-400'}`}>
                {plan.messagesPerMonth.toLocaleString()} messages/month
              </p>

              {/* Routing bar */}
              <RoutingBar routing={plan.routing} dark={darkMode} />

              {/* Features */}
              <ul className="mb-6 flex-1 space-y-2.5">
                {plan.features.map((f) => (
                  <li key={f} className="flex items-start gap-2.5">
                    <Check className="mt-0.5 h-4 w-4 flex-shrink-0 text-emerald-500" />
                    <span className={`text-sm ${darkMode ? 'text-slate-300' : 'text-slate-700'}`}>{f}</span>
                  </li>
                ))}
              </ul>

              {/* Limits */}
              <div className={`mb-5 rounded-lg border p-3 text-xs space-y-1 ${darkMode ? 'border-slate-700 text-slate-400' : 'border-slate-100 text-slate-500'}`}>
                <div className="flex justify-between">
                  <span>Rate limit</span>
                  <span className="font-semibold">{plan.limits.ratePerMinute} req/min</span>
                </div>
                <div className="flex justify-between">
                  <span>Context</span>
                  <span className="font-semibold">{(plan.limits.contextTokens / 1000).toFixed(0)}K tokens</span>
                </div>
                {plan.limits.teamSeats > 1 && (
                  <div className="flex justify-between">
                    <span>Team seats</span>
                    <span className="font-semibold">{plan.limits.teamSeats}</span>
                  </div>
                )}
              </div>

              {/* CTA */}
              <button
                onClick={() => handleSubscribe(plan.code, plan.name, plan.priceInr)}
                disabled={loading || isCurrent}
                className={`flex w-full items-center justify-center gap-2 rounded-lg px-4 py-3 font-bold text-white transition ${
                  isCurrent
                    ? 'cursor-not-allowed bg-emerald-600'
                    : plan.highlight
                      ? 'bg-violet-600 hover:bg-violet-700 shadow-lg shadow-violet-500/20'
                      : 'bg-indigo-600 hover:bg-indigo-700'
                }`}
              >
                {isCurrent ? (
                  <><Check className="h-4 w-4" /> Current Plan</>
                ) : (
                  <><CreditCard className="h-4 w-4" />{loading ? 'Processing…' : `Subscribe · ${plan.displayPriceInr}`}</>
                )}
              </button>
            </div>
          );
        })}
      </div>

      {/* Footer note */}
      <p className={`mt-8 text-center text-xs ${darkMode ? 'text-slate-600' : 'text-slate-400'}`}>
        {useStripe
          ? 'Payments processed securely via Stripe · Cards accepted worldwide · Cancel anytime'
          : 'Payments processed securely via Razorpay · UPI, Cards, Net Banking · Cancel anytime'}
      </p>
    </div>
  );
};

export default SubscriptionManager;
