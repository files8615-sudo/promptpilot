import React, { useState } from 'react';
import {
  Check, KeyRound, ShieldCheck, Users, Zap, Building2, TrendingUp, Briefcase,
} from 'lucide-react';
import { PLANS, PLAN_ORDER } from '../lib/plans';

const PLAN_ICONS = {
  free:       <KeyRound    className="h-5 w-5 text-slate-400" />,
  starter:    <ShieldCheck className="h-5 w-5 text-emerald-400" />,
  pro:        <Zap         className="h-5 w-5 text-violet-400" />,
  team:       <Users       className="h-5 w-5 text-cyan-400" />,
  business:   <Briefcase   className="h-5 w-5 text-amber-400" />,
  enterprise: <Building2   className="h-5 w-5 text-red-400" />,
};

const PLAN_BTN_TEXT = {
  free:       'Start Free',
  starter:    'Get Starter',
  pro:        'Upgrade to Pro',
  team:       'Choose Team',
  business:   'Choose Business',
  enterprise: 'Contact Sales',
};

/** Routing mix pill row */
function RoutingMix({ routing, dark }) {
  return (
    <div className="mb-4">
      <p className={`mb-2 text-xs font-semibold uppercase tracking-wide ${dark ? 'text-slate-500' : 'text-slate-400'}`}>
        Model Routing Mix
      </p>
      <div className="flex flex-wrap gap-1.5">
        {routing.map((r) => (
          <span
            key={r.provider}
            className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-semibold"
            style={{ background: `${r.color}22`, color: r.color, border: `1px solid ${r.color}44` }}
          >
            <span
              className="inline-block h-1.5 w-1.5 rounded-full"
              style={{ background: r.color }}
            />
            {r.label} {r.weightPct}%
          </span>
        ))}
      </div>
    </div>
  );
}

/** Margin badge — shown only in dev/admin mode */
function MarginBadge({ plan, dark }) {
  if (!plan.expectedAiCostInr || !plan.priceInr) return null;
  const margin = Math.round(((plan.priceInr - plan.expectedAiCostInr) / plan.priceInr) * 100);
  return (
    <div className={`mb-3 flex items-center gap-1.5 rounded-md px-2 py-1 text-xs ${dark ? 'bg-slate-700/50 text-slate-400' : 'bg-slate-100 text-slate-500'}`}>
      <TrendingUp className="h-3 w-3" />
      <span>~{margin}% margin · AI cost ≈ ₹{plan.expectedAiCostInr}/user</span>
    </div>
  );
}

const PricingView = ({ onSelectPlan, darkMode, showMargins = false }) => {
  const [billingCycle] = useState('monthly');

  // Main grid: Free, Starter, Pro, Team, Business (5 plans)
  // Enterprise shown separately in the dedicated enterprise strip below
  const visibleCodes = ['free', 'starter', 'pro', 'team', 'business'];

  return (
    <div className="mx-auto max-w-7xl px-4 py-10">
      {/* Header */}
      <div className="mb-10 text-center">
        <h2 className={`mb-3 text-3xl font-extrabold tracking-tight ${darkMode ? 'text-white' : 'text-slate-900'}`}>
          Simple, Transparent Pricing
        </h2>
        <p className={`mx-auto max-w-2xl text-base ${darkMode ? 'text-slate-400' : 'text-slate-600'}`}>
          India-native pricing. No hidden fees. Cancel anytime.
        </p>
        <div className={`mt-3 inline-flex items-center gap-2 rounded-full px-4 py-1.5 text-sm font-medium ${darkMode ? 'bg-slate-800 text-slate-300' : 'bg-slate-100 text-slate-600'}`}>
          All prices in INR · Powered by Razorpay UPI
        </div>
      </div>

      {/* Plan cards — 5-column grid on desktop */}
      <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-5 max-w-7xl mx-auto">
        {visibleCodes.map((code) => {
          const plan = PLANS[code];
          const isHighlight = plan.highlight;
          const isBusiness  = code === 'business';

          return (
            <div
              key={code}
              className={`relative flex flex-col rounded-xl border p-5 shadow-sm transition-all duration-200 hover:shadow-md ${
                darkMode ? 'border-slate-700 bg-slate-800' : 'border-slate-200 bg-white'
              } ${isHighlight ? 'ring-2 ring-violet-500 shadow-violet-500/10' : ''
              } ${isBusiness ? 'ring-2 ring-amber-500/60 shadow-amber-500/10' : ''}`}
            >
              {/* Badge (Most Popular / Best Value) */}
              {plan.badge && (
                <span
                  className={`absolute -top-3 left-1/2 -translate-x-1/2 rounded-full px-3 py-1 text-xs font-bold uppercase tracking-wide text-white shadow ${
                    isBusiness ? 'bg-amber-500' : 'bg-violet-600'
                  }`}
                >
                  {plan.badge}
                </span>
              )}

              {/* Icon + Name */}
              <div className="mb-4 flex items-center gap-3">
                <div className={`flex h-9 w-9 items-center justify-center rounded-lg ${darkMode ? 'bg-slate-700' : 'bg-slate-100'}`}>
                  {PLAN_ICONS[code]}
                </div>
                <div>
                  <h3 className={`text-base font-bold ${darkMode ? 'text-white' : 'text-slate-900'}`}>{plan.name}</h3>
                  <p className={`text-xs ${darkMode ? 'text-slate-500' : 'text-slate-400'}`}>{plan.runtimeMode}</p>
                </div>
              </div>

              {/* Price */}
              <div className="mb-4">
                <div className={`text-2xl font-black ${darkMode ? 'text-white' : 'text-slate-900'}`}>
                  {plan.displayPriceInr}
                </div>
                {plan.priceInr > 0 && (
                  <div className={`mt-0.5 text-xs ${darkMode ? 'text-slate-500' : 'text-slate-400'}`}>
                    ≈ {plan.displayPriceUsd} · {plan.messagesPerMonth.toLocaleString()} msgs/mo
                  </div>
                )}
                {plan.priceInr === 0 && (
                  <div className={`mt-0.5 text-xs ${darkMode ? 'text-slate-500' : 'text-slate-400'}`}>
                    {plan.messagesPerMonth} msgs/mo · BYOK only
                  </div>
                )}
              </div>

              {/* Tagline */}
              <p className={`mb-4 text-xs leading-relaxed ${darkMode ? 'text-slate-400' : 'text-slate-600'}`}>
                {plan.tagline}
              </p>

              {/* Routing mix */}
              {plan.isManaged && <RoutingMix routing={plan.routing} dark={darkMode} />}

              {/* Margin info (dev/admin only) */}
              {showMargins && <MarginBadge plan={plan} dark={darkMode} />}

              {/* Features */}
              <ul className="mb-5 flex-1 space-y-2">
                {plan.features.map((f) => (
                  <li key={f} className="flex items-start gap-2">
                    <Check className="mt-0.5 h-3.5 w-3.5 flex-shrink-0 text-emerald-500" />
                    <span className={`text-xs ${darkMode ? 'text-slate-300' : 'text-slate-700'}`}>{f}</span>
                  </li>
                ))}
              </ul>

              {/* Limits strip */}
              <div className={`mb-4 rounded-lg border p-3 text-xs space-y-1 ${darkMode ? 'border-slate-700 text-slate-400' : 'border-slate-100 text-slate-500'}`}>
                <div className="flex justify-between">
                  <span>Rate limit</span>
                  <span className="font-semibold">{plan.limits.ratePerMinute} req/min</span>
                </div>
                <div className="flex justify-between">
                  <span>Context window</span>
                  <span className="font-semibold">{(plan.limits.contextTokens / 1000).toFixed(0)}K tokens</span>
                </div>
                <div className="flex justify-between">
                  <span>Max output</span>
                  <span className="font-semibold">{(plan.maxTokensPerRequest / 1000).toFixed(0)}K tokens</span>
                </div>
                <div className="flex justify-between">
                  <span>History</span>
                  <span className="font-semibold">{plan.limits.historyDays} days</span>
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
                onClick={() => onSelectPlan(code)}
                className={`w-full rounded-lg px-4 py-2.5 text-sm font-bold transition-all duration-150 ${
                  isHighlight
                    ? 'bg-violet-600 text-white hover:bg-violet-700 shadow-lg shadow-violet-500/20'
                    : isBusiness
                      ? 'bg-amber-500 text-white hover:bg-amber-600 shadow-lg shadow-amber-500/20'
                      : darkMode
                        ? 'bg-slate-700 text-white hover:bg-slate-600'
                        : 'bg-slate-900 text-white hover:bg-slate-800'
                }`}
              >
                {PLAN_BTN_TEXT[code]}
              </button>
            </div>
          );
        })}
      </div>

      {/* Enterprise row */}
      <div className={`mt-8 mx-auto max-w-7xl rounded-xl border p-6 ${darkMode ? 'border-red-900/40 bg-red-950/20' : 'border-red-100 bg-red-50/50'}`}>
        <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4">
          <div className="flex items-center gap-4">
            <div className={`flex h-10 w-10 items-center justify-center rounded-lg ${darkMode ? 'bg-slate-700' : 'bg-white border border-slate-200'}`}>
              {PLAN_ICONS.enterprise}
            </div>
            <div>
              <h3 className={`font-bold ${darkMode ? 'text-white' : 'text-slate-900'}`}>
                Enterprise — ₹9,999/mo
              </h3>
              <p className={`text-sm ${darkMode ? 'text-slate-400' : 'text-slate-600'}`}>
                25,000 msgs · Claude Sonnet 4 (40%) + GPT-5 (20%) + Gemini 2.5 Pro · SSO · Tenant isolation · Unlimited seats
              </p>
            </div>
          </div>
          <button
            onClick={() => onSelectPlan('enterprise')}
            className={`flex-shrink-0 rounded-lg border px-6 py-2.5 text-sm font-bold transition ${
              darkMode
                ? 'border-red-500/50 text-red-400 hover:bg-red-500/10'
                : 'border-red-400 text-red-600 hover:bg-red-50'
            }`}
          >
            Get Enterprise
          </button>
        </div>
      </div>

      {/* FAQ strip */}
      <div className={`mt-8 text-center text-sm ${darkMode ? 'text-slate-500' : 'text-slate-400'}`}>
        All plans include a 7-day free trial · Payments via Razorpay UPI / Cards · Cancel anytime
      </div>
    </div>
  );
};

export default PricingView;
