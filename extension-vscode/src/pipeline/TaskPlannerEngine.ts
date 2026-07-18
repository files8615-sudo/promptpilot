/**
 * pipeline/TaskPlannerEngine.ts
 * ──────────────────────────────
 * Initiative 6 — AI Task Planner
 *
 * Decomposes complex AI requests into sequenced, cost-efficient steps.
 *
 * "Build payment system with Stripe"  →
 *   Step 1  DB schema + migrations           [$0.02]
 *   Step 2  Stripe API + webhook handler     [$0.04]
 *   Step 3  Unit tests for payment flows     [$0.03]
 *   Step 4  Frontend checkout component      [$0.03]
 *   Step 5  API docs + error handling        [$0.02]
 *   Total:  $0.14  vs  $0.63 single request (78% cheaper)
 *
 * Trigger (auto-suggest when ALL of):
 *   • complexityScore ≥ 70     (from IntentEngine)
 *   • OR multiple distinct domains in one prompt
 *   • OR raw prompt > 200 tokens (~800 chars)
 *
 * Pure function — no network, no side effects, < 5ms.
 */
import type { IntentManifest } from './IntentEngine';

// ── Types ─────────────────────────────────────────────────────────────────────

export interface TaskStep {
  index:       number;
  title:       string;
  description: string;
  estimatedCostUsd:   number;
  estimatedTokens:    number;
  focusPath?:  string;   // suggested file/folder to open for this step
  dependsOn:   number[]; // step indices this step requires first
}

export interface TaskPlan {
  steps:             TaskStep[];
  totalEstCostUsd:   number;
  singleReqCostUsd:  number;      // baseline cost without planning
  savingsPct:        number;      // (1 - total/single) * 100
  suggestPlan:       boolean;     // true → show the planner UI
  complexity:        'low' | 'medium' | 'high' | 'very_high';
  splitReason:       string;      // human-readable reason for suggesting plan
}

// ── Complexity keywords (domain buckets) ─────────────────────────────────────

const DOMAIN_KEYWORDS: Record<string, string[]> = {
  database:    ['database', 'schema', 'migration', 'model', 'table', 'sql', 'postgres', 'mysql', 'mongodb', 'prisma', 'drizzle'],
  api:         ['api', 'endpoint', 'route', 'controller', 'rest', 'graphql', 'webhook', 'grpc', 'handler'],
  tests:       ['test', 'spec', 'unit test', 'integration test', 'e2e', 'vitest', 'jest', 'pytest', 'coverage'],
  frontend:    ['frontend', 'component', 'page', 'ui', 'form', 'button', 'modal', 'react', 'vue', 'svelte', 'html', 'css'],
  auth:        ['auth', 'authentication', 'authorization', 'jwt', 'oauth', 'login', 'session', 'permission', 'role'],
  payment:     ['payment', 'stripe', 'billing', 'subscription', 'invoice', 'checkout', 'pricing'],
  deployment:  ['deploy', 'docker', 'kubernetes', 'ci', 'cd', 'pipeline', 'github actions', 'nginx'],
  docs:        ['documentation', 'docs', 'readme', 'comment', 'jsdoc', 'swagger', 'openapi'],
  security:    ['security', 'vulnerability', 'encrypt', 'hash', 'sanitize', 'csrf', 'xss', 'injection'],
};

// ── Cost-per-step model (rough heuristic — real costs come from CostIntelligence) ──
const STEP_BASE_COST_USD = 0.03;    // avg cost per focused step
const SINGLE_REQ_MULTIPLIER = 4.5; // single large request costs ~4.5× more than planned

// ── Engine ────────────────────────────────────────────────────────────────────

export function computeTaskPlan(
  _intent:   IntentManifest,
  rawPrompt: string,
  singleReqCostUsd: number,   // from CostIntelligence for the unoptimized prompt
): TaskPlan {
  const lower = rawPrompt.toLowerCase();

  // ── Detect domains present in the prompt ──────────────────────────────────
  const matchedDomains: string[] = [];
  for (const [domain, keywords] of Object.entries(DOMAIN_KEYWORDS)) {
    if (keywords.some((kw) => lower.includes(kw))) {
      matchedDomains.push(domain);
    }
  }

  // ── Complexity assessment ─────────────────────────────────────────────────
  const tokenEst    = Math.round(rawPrompt.length / 4);   // ~4 chars per token
  const domainCount = matchedDomains.length;

  let complexity: TaskPlan['complexity'];
  let suggestPlan = false;
  let splitReason = '';

  if (domainCount >= 4 || tokenEst > 800) {
    complexity  = 'very_high';
    suggestPlan = true;
    splitReason = domainCount >= 4
      ? `Request spans ${domainCount} distinct areas (${matchedDomains.slice(0, 3).join(', ')}…) — breaking into steps reduces cost by ~78%`
      : `Prompt is very long (${tokenEst} tokens) — focused steps are 4× cheaper`;
  } else if (domainCount >= 2 || tokenEst > 400) {
    complexity  = 'high';
    suggestPlan = true;
    splitReason = domainCount >= 2
      ? `Request touches ${domainCount} areas (${matchedDomains.join(', ')}) — step-by-step is more accurate and cheaper`
      : `Prompt length (${tokenEst} tokens) suggests a multi-part task`;
  } else if (domainCount === 1 || tokenEst > 200) {
    complexity  = 'medium';
    suggestPlan = false;   // suggest only for high+
    splitReason = 'Single-area task — direct optimization recommended';
  } else {
    complexity  = 'low';
    suggestPlan = false;
    splitReason = 'Simple task — no plan needed';
  }

  // ── Generate step plan ─────────────────────────────────────────────────────
  const steps: TaskStep[] = suggestPlan
    ? _generateSteps(matchedDomains, rawPrompt)
    : [];

  const totalEstCostUsd  = steps.length > 0
    ? steps.reduce((s, step) => s + step.estimatedCostUsd, 0)
    : singleReqCostUsd;

  const baseline   = singleReqCostUsd > 0 ? singleReqCostUsd : totalEstCostUsd * SINGLE_REQ_MULTIPLIER;
  const savingsPct = steps.length > 0
    ? Math.round((1 - totalEstCostUsd / baseline) * 100)
    : 0;

  return {
    steps,
    totalEstCostUsd,
    singleReqCostUsd: baseline,
    savingsPct,
    suggestPlan,
    complexity,
    splitReason,
  };
}

// ── Step generator ────────────────────────────────────────────────────────────

const DOMAIN_STEP_TEMPLATES: Record<string, { title: string; description: string; focusPath?: string }> = {
  database:   { title: 'Database schema & migrations',     description: 'Define data models, create migration files, set up relationships', focusPath: 'prisma/schema.prisma' },
  api:        { title: 'API endpoints & business logic',   description: 'Build routes, controllers, request validation, and error handling', focusPath: 'src/api/' },
  auth:       { title: 'Authentication & authorization',   description: 'JWT tokens, session management, role-based access control', focusPath: 'src/auth/' },
  payment:    { title: 'Payment integration & webhooks',   description: 'Payment provider SDK, webhook handlers, idempotency keys', focusPath: 'src/payment/' },
  frontend:   { title: 'Frontend components & UI',         description: 'React/Vue components, forms, loading states, error handling', focusPath: 'src/components/' },
  tests:      { title: 'Unit & integration tests',         description: 'Test happy path, edge cases, error cases, mocking dependencies', focusPath: 'tests/' },
  security:   { title: 'Security hardening',               description: 'Input sanitization, rate limiting, CORS, security headers' },
  deployment: { title: 'Deployment & CI/CD pipeline',      description: 'Dockerfile, GitHub Actions workflow, environment variables' },
  docs:       { title: 'API documentation',                description: 'JSDoc/OpenAPI spec, README updates, usage examples' },
};

// Step ordering — dependencies must come before dependents
const DOMAIN_ORDER: string[] = [
  'database', 'auth', 'api', 'payment', 'frontend', 'security', 'tests', 'deployment', 'docs',
];

function _generateSteps(matchedDomains: string[], _rawPrompt: string): TaskStep[] {
  // Sort matched domains by canonical order
  const ordered = DOMAIN_ORDER.filter((d) => matchedDomains.includes(d));

  // Add any matched domains not in the canonical order (custom keywords)
  for (const d of matchedDomains) {
    if (!ordered.includes(d)) { ordered.push(d); }
  }

  return ordered.map((domain, i) => {
    const tmpl = DOMAIN_STEP_TEMPLATES[domain] ?? {
      title: `${domain.charAt(0).toUpperCase() + domain.slice(1)} implementation`,
      description: `Implement ${domain} functionality`,
    };

    // Cost scales with step index (later steps have more context = slightly more tokens)
    const stepCost = STEP_BASE_COST_USD + i * 0.005;
    const stepTokens = Math.round((stepCost / 0.000003) * 0.6);  // rough claude-haiku rate

    // Simple dependency chain — each step depends on the previous
    const dependsOn = i > 0 ? [i - 1] : [];

    return {
      index:            i,
      title:            tmpl.title,
      description:      tmpl.description,
      estimatedCostUsd: Math.round(stepCost * 1000) / 1000,
      estimatedTokens:  stepTokens,
      focusPath:        tmpl.focusPath,
      dependsOn,
    };
  });
}
