/**
 * plans.ts — Single source of truth for plan data in the frontend.
 * Mirrors services/plan_config.py exactly.
 * All prices are INR-first. USD is derived at ₹83/USD.
 *
 * NEVER hardcode plan data in components — always import from here.
 */

export const INR_TO_USD = 83;

export type PlanCode = 'free' | 'starter' | 'pro' | 'team' | 'enterprise';

export interface PlanRouting {
  provider: string;
  label: string;
  weightPct: number;
  color: string;
}

export interface Plan {
  code: PlanCode;
  name: string;
  tagline: string;
  priceInr: number;
  priceUsd: number;
  displayPriceInr: string;
  displayPriceUsd: string;
  messagesPerMonth: number;
  highlight: boolean;
  badge?: string;
  color: string;
  badgeBg: string;
  features: string[];
  limits: {
    monthlyCredits: number;
    ratePerMinute: number;
    teamSeats: number;
    contextTokens: number;
    historyDays: number;
    semanticCache: number;
  };
  routing: PlanRouting[];
  /** Expected AI cost per user per month (INR) — for internal display */
  expectedAiCostInr: number;
  targetMarginPct: number;
  runtimeMode: string;
  isManaged: boolean;
}

export const PLANS: Record<PlanCode, Plan> = {
  free: {
    code: 'free',
    name: 'Free',
    tagline: 'BYOK-only developer access',
    priceInr: 0,
    priceUsd: 0,
    displayPriceInr: 'Free',
    displayPriceUsd: '$0/mo',
    messagesPerMonth: 50,
    highlight: false,
    color: '#64748b',
    badgeBg: '#1e293b',
    features: [
      'BYOK support (bring your own API key)',
      'Basic prompt optimization',
      '50 messages/month',
      '7-day prompt history',
    ],
    limits: { monthlyCredits: 0, ratePerMinute: 5, teamSeats: 1, contextTokens: 2000, historyDays: 7, semanticCache: 0 },
    routing: [{ provider: 'Groq Llama 3.1 8B', label: 'Groq 8B', weightPct: 100, color: '#f97316' }],
    expectedAiCostInr: 0,
    targetMarginPct: 100,
    runtimeMode: 'Economy Runtime (BYOK)',
    isManaged: false,
  },

  starter: {
    code: 'starter',
    name: 'Starter',
    tagline: '500 AI messages/month — perfect for individuals',
    priceInr: 99,
    priceUsd: Math.round((99 / INR_TO_USD) * 100) / 100,
    displayPriceInr: '₹99/mo',
    displayPriceUsd: '$1.19/mo',
    messagesPerMonth: 500,
    highlight: false,
    color: '#10b981',
    badgeBg: '#064e3b',
    features: [
      '500 AI messages/month',
      'Managed API keys (no setup needed)',
      'Smart routing: Groq 8B + Gemini Flash',
      'Savings dashboard',
      '30-day prompt history',
      'Email support',
    ],
    limits: { monthlyCredits: 500, ratePerMinute: 20, teamSeats: 1, contextTokens: 8000, historyDays: 30, semanticCache: 0 },
    routing: [
      { provider: 'Groq Llama 3.1 8B', label: 'Groq 8B', weightPct: 75, color: '#f97316' },
      { provider: 'Gemini 2.0 Flash',  label: 'Gemini Flash', weightPct: 25, color: '#3b82f6' },
    ],
    expectedAiCostInr: 5,
    targetMarginPct: 95,
    runtimeMode: 'Economy Managed Runtime',
    isManaged: true,
  },

  pro: {
    code: 'pro',
    name: 'Pro',
    tagline: '1,500 messages with smart multi-model routing',
    priceInr: 599,
    priceUsd: Math.round((599 / INR_TO_USD) * 100) / 100,
    displayPriceInr: '₹599/mo',
    displayPriceUsd: '$7.22/mo',
    messagesPerMonth: 1500,
    highlight: true,
    badge: 'Most Popular',
    color: '#8b5cf6',
    badgeBg: '#4c1d95',
    features: [
      '1,500 AI messages/month',
      'Multi-model routing (Groq + Gemini + Claude Haiku + GPT-4o Mini)',
      'Semantic cache (faster + cheaper repeat queries)',
      'Reasoning & agent modes',
      'API access',
      'ROI & savings dashboard',
      '90-day prompt history',
      'Secret detection in prompts',
      'Priority support',
    ],
    limits: { monthlyCredits: 1500, ratePerMinute: 60, teamSeats: 1, contextTokens: 32000, historyDays: 90, semanticCache: 1000 },
    routing: [
      { provider: 'Groq Llama 3.3 70B',   label: 'Groq 70B',      weightPct: 45, color: '#f97316' },
      { provider: 'Gemini 2.0 Flash',      label: 'Gemini Flash',  weightPct: 30, color: '#3b82f6' },
      { provider: 'Claude Haiku 3.5',      label: 'Claude Haiku',  weightPct: 20, color: '#ec4899' },
      { provider: 'GPT-4o Mini',           label: 'GPT-4o Mini',   weightPct: 5,  color: '#22c55e' },
    ],
    expectedAiCostInr: 65,
    targetMarginPct: 89,
    runtimeMode: 'Balanced Smart Runtime',
    isManaged: true,
  },

  team: {
    code: 'team',
    name: 'Team',
    tagline: '6,000 messages with quality routing, workspace & audit logs',
    priceInr: 1999,
    priceUsd: Math.round((1999 / INR_TO_USD) * 100) / 100,
    displayPriceInr: '₹1,999/mo',
    displayPriceUsd: '$24.08/mo',
    messagesPerMonth: 6000,
    highlight: false,
    color: '#06b6d4',
    badgeBg: '#164e63',
    features: [
      '6,000 AI messages/month',
      'Quality routing (Claude Haiku + GPT-4o Mini emphasis)',
      'Shared team workspace (up to 5 seats)',
      'Admin controls & workspace policies',
      'Audit logs',
      'Priority routing queue',
      '180-day prompt history',
      'Team semantic cache',
      'Enforced privacy mode',
    ],
    limits: { monthlyCredits: 6000, ratePerMinute: 120, teamSeats: 5, contextTokens: 64000, historyDays: 180, semanticCache: 5000 },
    routing: [
      { provider: 'Groq Llama 3.3 70B',   label: 'Groq 70B',      weightPct: 20, color: '#f97316' },
      { provider: 'Gemini 2.0 Flash',      label: 'Gemini Flash',  weightPct: 35, color: '#3b82f6' },
      { provider: 'Claude Haiku 3.5',      label: 'Claude Haiku',  weightPct: 30, color: '#ec4899' },
      { provider: 'GPT-4o Mini',           label: 'GPT-4o Mini',   weightPct: 15, color: '#22c55e' },
    ],
    expectedAiCostInr: 181,
    targetMarginPct: 91,
    runtimeMode: 'Quality Collaborative Runtime',
    isManaged: true,
  },

  enterprise: {
    code: 'enterprise',
    name: 'Enterprise',
    tagline: 'Dedicated routing, SLA guarantees, and enterprise compliance',
    priceInr: 0,
    priceUsd: 0,
    displayPriceInr: 'Custom',
    displayPriceUsd: 'Custom',
    messagesPerMonth: 100000,
    highlight: false,
    color: '#f59e0b',
    badgeBg: '#451a03',
    features: [
      '100,000+ messages/month',
      'Dedicated routing pool (Claude Sonnet + GPT-4o)',
      'SLA guarantees & priority support',
      'Enterprise compliance & audit logs',
      'Custom organization policies',
      'Tenant isolation',
      'Custom pricing',
    ],
    limits: { monthlyCredits: 1000000, ratePerMinute: 1000, teamSeats: 9999, contextTokens: 128000, historyDays: 365, semanticCache: 50000 },
    routing: [
      { provider: 'Claude Sonnet 4.5',  label: 'Claude Sonnet', weightPct: 40, color: '#ec4899' },
      { provider: 'GPT-4o',             label: 'GPT-4o',        weightPct: 30, color: '#22c55e' },
      { provider: 'Gemini 2.0 Flash',   label: 'Gemini Flash',  weightPct: 20, color: '#3b82f6' },
      { provider: 'Groq Llama 3.3 70B', label: 'Groq 70B',      weightPct: 10, color: '#f97316' },
    ],
    expectedAiCostInr: 0,
    targetMarginPct: 0,
    runtimeMode: 'Dedicated Intelligent Runtime',
    isManaged: true,
  },
};

export const PLAN_ORDER: PlanCode[] = ['free', 'starter', 'pro', 'team', 'enterprise'];
export const BILLABLE_PLANS: PlanCode[] = ['starter', 'pro', 'team'];

export function getPlan(code: string): Plan {
  return PLANS[(code?.toLowerCase() as PlanCode)] ?? PLANS.free;
}

export function getNextPlan(code: string): Plan | null {
  const idx = PLAN_ORDER.indexOf(code as PlanCode);
  if (idx === -1 || idx >= PLAN_ORDER.length - 1) return null;
  return PLANS[PLAN_ORDER[idx + 1]];
}

export function isPaidPlan(code: string): boolean {
  return BILLABLE_PLANS.includes(code as PlanCode);
}

export function isProOrAbove(code: string): boolean {
  const idx = PLAN_ORDER.indexOf(code as PlanCode);
  return idx >= PLAN_ORDER.indexOf('pro');
}
