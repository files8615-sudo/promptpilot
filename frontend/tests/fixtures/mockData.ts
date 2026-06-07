/**
 * Shared API mock fixtures for all E2E tests.
 * Intercepts /api/* calls and returns deterministic JSON.
 * Guarantees zero external API dependencies + repeatable results.
 */
import { type Page } from '@playwright/test';

// ── Mock analysis result ──────────────────────────────────────────────────────

export const MOCK_ANALYSIS_RESULT = {
  id: 'mock-result-001',
  raw_prompt: 'Write a blog post about productivity tips for remote workers',
  best_prompt: 'You are an expert content writer specializing in remote work productivity. Write a comprehensive, actionable blog post about productivity tips for remote workers. Structure with H2 headers, include 5-7 specific tips with examples, and conclude with a summary. Tone: professional yet conversational. Length: 1200-1500 words.',
  analysis: {
    task_type: 'content_generation',
    domain: 'productivity',
    tone: 'professional',
    output_format: 'blog_post',
    missing_fields: [],
  },
  scorecards: [
    { dimension: 'clarity', total_score: 9, details: 'Well structured' },
    { dimension: 'specificity', total_score: 8, details: 'Good constraints' },
  ],
  compression_report: {
    reduction_pct: 32,
    compressed_tokens: 42,
    cost_saved_inr: 0.002,
  },
  cost_estimate: {
    estimated_total_tokens: 180,
    estimated_input_tokens: 62,
    estimated_cost_inr: 0.008,
  },
  roi_audit: {
    baseline: { model: 'gpt-4', estimated_cost_usd: 0.0031, token_count: 62 },
    optimized: { model: 'gpt-4', actual_cost_usd: 0.0021, token_count: 42 },
    delta: { cost_saved_usd: 0.001, cost_saved_pct: 32, quality_delta: 2, token_reduction_pct: 32 },
    trust_signals: { proof_status: 'strong', trace_id: 'trace-mock-001', fallback_triggered: false },
    aha_moment: 'Your optimized prompt saves 32% tokens with +2 quality improvement.',
  },
  predictability_report: {
    consistency_pct: 91,
    hallucination_risk: 'low',
    structure_reliability: 'high',
    estimated_retries_avoided: 2,
  },
  scoring_engine: { total_score: 8.5, badge: 'Production Ready' },
  ai_evaluation: { score: 9, badge: 'Excellent', feedback: 'Clear, specific, well-constrained prompt.' },
  model_info: { provider: 'openai', model: 'gpt-4' },
  optimization_data: { enabled: true },
  created_at: new Date().toISOString(),
};

// ── Mock history items ────────────────────────────────────────────────────────

export const MOCK_HISTORY_ITEMS = Array.from({ length: 15 }, (_, i) => ({
  ...MOCK_ANALYSIS_RESULT,
  id: `mock-history-${i + 1}`,
  raw_prompt: `Test prompt number ${i + 1}: ${['Write documentation', 'Create API spec', 'Draft email', 'Build landing page', 'Analyze data'][i % 5]}`,
  best_prompt: `Optimized version of prompt ${i + 1} with enhanced clarity and structure.`,
  created_at: new Date(Date.now() - i * 86400000).toISOString(),
  analysis: {
    ...MOCK_ANALYSIS_RESULT.analysis,
    task_type: ['content_generation', 'code_generation', 'data_analysis', 'email_writing', 'api_design'][i % 5],
    domain: ['productivity', 'engineering', 'marketing', 'sales', 'design'][i % 5],
  },
  compression_report: {
    reduction_pct: 10 + (i * 5) % 40,
    compressed_tokens: 30 + i * 3,
    cost_saved_inr: 0.001 + i * 0.0005,
  },
  scoring_engine: { total_score: 6 + (i % 4), badge: i % 4 >= 2 ? 'Production Ready' : 'Needs Work' },
}));

// ── Route interceptor ─────────────────────────────────────────────────────────

export async function setupMockAPI(page: Page): Promise<void> {
  // Intercept any /api/* calls
  await page.route('**/api/analyze', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(MOCK_ANALYSIS_RESULT),
    });
  });

  await page.route('**/api/history', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(MOCK_HISTORY_ITEMS),
    });
  });

  await page.route('**/api/prompts/**', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ ok: true }),
    });
  });

  // Auth endpoints
  await page.route('**/auth/**', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        user: { id: 'test-user', email: 'test@example.com' },
        access_token: 'mock-jwt-token',
      }),
    });
  });
}

// ── Inject mock data into app state via localStorage ──────────────────────────

export async function injectMockState(page: Page): Promise<void> {
  await page.addInitScript(() => {
    // Enable feature flags for testing
    localStorage.setItem('__ff_overrides', JSON.stringify({
      DIFF_VIEWER: true,
      DATA_GRID: true,
      WORKER_DIFF: false,  // Workers disabled in test for determinism
      WORKER_GRID: false,
      LOCAL_FIRST: false,
    }));
  });
}
