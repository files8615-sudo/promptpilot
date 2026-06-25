/**
 * plans.ts — Single source of truth for plan data in the frontend.
 * Mirrors services/plan_config.py exactly (June 2026 Edition).
 * All prices are INR-first. USD is derived at ₹83/USD.
 *
 * Plan ladder:
 *   Free → Starter → Pro → Team → Business → Enterprise
 *
 * NEVER hardcode plan data in components — always import from here.
 */

export const INR_TO_USD = 83;

export type PlanCode = 'free' | 'starter' | 'pro' | 'team' | 'business' | 'enterprise';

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
  maxTokensPerRequest: number;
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
  /** Expected AI cost per user per month (INR) — for internal/admin display */
  expectedAiCostInr: number;
  targetMarginPct: number;
  runtimeMode: string;
  isManaged: boolean;
}

export const PLANS: Record<PlanCode, Plan> = {
  free: {
    code: 'free',
    name: 'Free',
    tagline: 'BYOK-only developer access — bring your own API key',
    priceInr: 0,
    priceUsd: 0,
    displayPriceInr: 'Free',
    displayPriceUsd: '$0/mo',
    messagesPerMonth: 50,
    maxTokensPerRequest: 500,
    highlight: false,
    color: '#64748b',
    badgeBg: '#1e293b',
    features: [
      'BYOK support (bring your own API key)',
      'Basic prompt optimization',
      '50 messages/month',
      '7-day prompt history',
    ],
    limits: { monthlyCredits: 0, ratePerMinute: 5, teamSeats: 1, contextTokens: 2_000, historyDays: 7, semanticCache: 0 },
    routing: [{ provider: 'Groq Llama 3.1 8B', label: 'Groq 8B', weightPct: 100, color: '#f97316' }],
    expectedAiCostInr: 0,
    targetMarginPct: 100,
    runtimeMode: 'Economy Runtime (BYOK)',
    isManaged: false,
  },

  starter: {
    code: 'starter',
    name: 'Starter',
    tagline: '500 AI messages/month — economy routing with Groq + Gemini 2.5 Flash',
    priceInr: 99,
    priceUsd: Math.round((99 / INR_TO_USD) * 100) / 100,
    displayPriceInr: '₹99/mo',
    displayPriceUsd: '$1.19/mo',
    messagesPerMonth: 500,
    maxTokensPerRequest: 1_000,
    highlight: false,
    color: '#10b981',
    badgeBg: '#064e3b',
    features: [
      '500 AI messages/month',
      'Managed API keys (no setup needed)',
      'Smart routing: Groq Llama 3.1 8B + Gemini 2.5 Flash',
      'Savings dashboard',
      '30-day prompt history',
      'Email support',
    ],
    limits: { monthlyCredits: 500, ratePerMinute: 20, teamSeats: 1, contextTokens: 8_000, historyDays: 30, semanticCache: 0 },
    routing: [
      { provider: 'Groq Llama 3.1 8B', label: 'Groq 8B',      weightPct: 80, color: '#f97316' },
      { provider: 'Gemini 2.5 Flash',  label: 'Gemini Flash',  weightPct: 20, color: '#3b82f6' },
    ],
    expectedAiCostInr: 3,
    targetMarginPct: 96.6,
    runtimeMode: 'Economy Managed Runtime',
    isManaged: true,
  },

  pro: {
    code: 'pro',
    name: 'Pro',
    tagline: '1,500 messages with Claude Haiku 3.5 + Groq 70B smart routing',
    priceInr: 599,
    priceUsd: Math.round((599 / INR_TO_USD) * 100) / 100,
    displayPriceInr: '₹599/mo',
    displayPriceUsd: '$7.22/mo',
    messagesPerMonth: 1_500,
    maxTokensPerRequest: 4_000,
    highlight: true,
    badge: 'Most Popular',
    color: '#8b5cf6',
    badgeBg: '#4c1d95',
    features: [
      '1,500 AI messages/month',
      'Multi-model routing (Groq 70B + Gemini 2.5 Flash + Claude Haiku 3.5 + GPT-5 Mini)',
      'Semantic cache (faster + cheaper repeat queries)',
      'Reasoning & agent modes',
      'API access',
      'ROI & savings dashboard',
      '90-day prompt history',
      'Secret detection in prompts',
      'Priority support',
    ],
    limits: { monthlyCredits: 1_500, ratePerMinute: 60, teamSeats: 1, contextTokens: 32_000, historyDays: 90, semanticCache: 1_000 },
    routing: [
      { provider: 'Groq Llama 3.3 70B', label: 'Groq 70B',      weightPct: 45, color: '#f97316' },
      { provider: 'Gemini 2.5 Flash',   label: 'Gemini Flash',   weightPct: 30, color: '#3b82f6' },
      { provider: 'Claude Haiku 3.5',   label: 'Claude Haiku',   weightPct: 20, color: '#ec4899' },
      { provider: 'GPT-5 Mini',         label: 'GPT-5 Mini',     weightPct: 5,  color: '#22c55e' },
    ],
    expectedAiCostInr: 66,
    targetMarginPct: 89,
    runtimeMode: 'Balanced Smart Runtime',
    isManaged: true,
  },

  team: {
    code: 'team',
    name: 'Team',
    tagline: '6,000 messages with Claude Haiku 3.5 primary routing, workspace & audit logs',
    priceInr: 1_999,
    priceUsd: Math.round((1_999 / INR_TO_USD) * 100) / 100,
    displayPriceInr: '₹1,999/mo',
    displayPriceUsd: '$24.08/mo',
    messagesPerMonth: 6_000,
    maxTokensPerRequest: 6_000,
    highlight: false,
    color: '#06b6d4',
    badgeBg: '#164e63',
    features: [
      '6,000 AI messages/month',
      'Quality routing: Claude Haiku 3.5 + GPT-5 Mini emphasis',
      'Shared team workspace (up to 5 seats)',
      'Admin controls & workspace policies',
      'Audit logs',
      'Priority routing queue',
      '180-day prompt history',
      'Team semantic cache',
      'Enforced privacy mode',
    ],
    limits: { monthlyCredits: 6_000, ratePerMinute: 120, teamSeats: 5, contextTokens: 64_000, historyDays: 180, semanticCache: 5_000 },
    routing: [
      { provider: 'Groq Llama 3.3 70B', label: 'Groq 70B',      weightPct: 35, color: '#f97316' },
      { provider: 'Gemini 2.5 Flash',   label: 'Gemini Flash',   weightPct: 25, color: '#3b82f6' },
      { provider: 'Claude Haiku 3.5',   label: 'Claude Haiku',   weightPct: 30, color: '#ec4899' },
      { provider: 'GPT-5 Mini',         label: 'GPT-5 Mini',     weightPct: 10, color: '#22c55e' },
    ],
    expectedAiCostInr: 254,
    targetMarginPct: 87.3,
    runtimeMode: 'Quality Collaborative Runtime',
    isManaged: true,
  },

  business: {
    code: 'business',
    name: 'Business',
    tagline: '15,000 messages with Claude Haiku 3.5 primary routing, 15 seats & priority support',
    priceInr: 4_999,
    priceUsd: Math.round((4_999 / INR_TO_USD) * 100) / 100,
    displayPriceInr: '₹4,999/mo',
    displayPriceUsd: '$60.23/mo',
    messagesPerMonth: 15_000,
    maxTokensPerRequest: 6_000,
    highlight: false,
    badge: 'Best Value',
    color: '#f59e0b',
    badgeBg: '#78350f',
    features: [
      '15,000 AI messages/month',
      'Premium routing: Claude Haiku 3.5 (40%) primary',
      'Up to 15 team seats',
      'Full admin controls & workspace policies',
      'Audit logs & compliance exports',
      'Priority routing queue & priority support',
      '270-day prompt history',
      'Advanced semantic cache',
      'Enforced privacy mode',
      'API access with higher rate limits',
    ],
    limits: { monthlyCredits: 15_000, ratePerMinute: 300, teamSeats: 15, contextTokens: 128_000, historyDays: 270, semanticCache: 20_000 },
    routing: [
      { provider: 'Groq Llama 3.3 70B', label: 'Groq 70B',      weightPct: 20, color: '#f97316' },
      { provider: 'Gemini 2.5 Flash',   label: 'Gemini Flash',   weightPct: 20, color: '#3b82f6' },
      { provider: 'Claude Haiku 3.5',   label: 'Claude Haiku',   weightPct: 40, color: '#ec4899' },
      { provider: 'GPT-5 Mini',         label: 'GPT-5 Mini',     weightPct: 20, color: '#22c55e' },
    ],
    expectedAiCostInr: 585,
    targetMarginPct: 88.3,
    runtimeMode: 'Premium Quality Runtime',
    isManaged: true,
  },

  enterprise: {
    code: 'enterprise',
    name: 'Enterprise',
    tagline: '25,000 messages with Claude Sonnet 4, SSO, dedicated routing & compliance',
    priceInr: 9_999,
    priceUsd: Math.round((9_999 / INR_TO_USD) * 100) / 100,
    displayPriceInr: '₹9,999/mo',
    displayPriceUsd: '$120.47/mo',
    messagesPerMonth: 25_000,
    maxTokensPerRequest: 8_000,
    highlight: false,
    color: '#ef4444',
    badgeBg: '#450a0a',
    features: [
      '25,000 messages/month',
      'Dedicated routing: Claude Sonnet 4 (40%) + GPT-5 (20%)',
      'Unlimited team seats',
      'SSO & SCIM provisioning',
      'SLA guarantees & priority support',
      'Enterprise compliance & audit logs',
      'Custom organization policies',
      'Tenant isolation',
      'Custom pricing available',
    ],
    limits: { monthlyCredits: 25_000, ratePerMinute: 1_000, teamSeats: 9999, contextTokens: 200_000, historyDays: 365, semanticCache: 50_000 },
    routing: [
      { provider: 'Claude Sonnet 4',    label: 'Claude Sonnet',  weightPct: 40, color: '#ec4899' },
      { provider: 'GPT-5',              label: 'GPT-5',           weightPct: 20, color: '#22c55e' },
      { provider: 'Gemini 2.5 Pro',     label: 'Gemini Pro',      weightPct: 20, color: '#6366f1' },
      { provider: 'Gemini 2.5 Flash',   label: 'Gemini Flash',    weightPct: 20, color: '#3b82f6' },
    ],
    expectedAiCostInr: 4166,
    targetMarginPct: 58.3,
    runtimeMode: 'Dedicated Intelligent Runtime',
    isManaged: true,
  },
};

export const PLAN_ORDER: PlanCode[] = ['free', 'starter', 'pro', 'team', 'business', 'enterprise'];
export const BILLABLE_PLANS: PlanCode[] = ['starter', 'pro', 'team', 'business', 'enterprise'];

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

export function isBusinessOrAbove(code: string): boolean {
  const idx = PLAN_ORDER.indexOf(code as PlanCode);
  return idx >= PLAN_ORDER.indexOf('business');
}

export function isEnterpriseOrAbove(code: string): boolean {
  return code === 'enterprise';
}
