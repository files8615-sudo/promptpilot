import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useStore } from '../../src/store';

const axiosState = vi.hoisted(() => {
  const client = {
    post: vi.fn(),
    get: vi.fn(),
    interceptors: {
      request: { use: vi.fn() },
      response: { use: vi.fn() },
    },
  };

  return {
    client,
    create: vi.fn(() => client),
  };
});

vi.mock('axios', () => ({
  default: { create: axiosState.create },
  create: axiosState.create,
}));

import { apiService } from '../../src/api';

function resetState(): void {
  useStore.getState().reset();
  vi.clearAllMocks();
}

describe('apiService', () => {
  beforeEach(() => {
    resetState();
  });

  it('rejects invalid backend URLs before creating requests', () => {
    expect(() => apiService.setBaseUrl('http://example.com')).toThrow(/https:\/\//);
    expect(() => apiService.setBaseUrl('not-a-url')).toThrow(/Invalid API URL/);
  });

  it('wraps backend timeout failures deterministically', async () => {
    axiosState.client.post.mockRejectedValueOnce(new Error('timeout of 30000ms exceeded'));

    await expect(
      apiService.analyzePrompt({ prompt: 'Explain this snippet' })
    ).rejects.toThrow('Failed to analyze prompt: Error: timeout of 30000ms exceeded');
  });

  it('wraps offline backend failures deterministically', async () => {
    axiosState.client.get.mockRejectedValueOnce(new Error('connect ECONNREFUSED 127.0.0.1:8000'));

    await expect(apiService.getWorkspaceContext()).rejects.toThrow(
      'Failed to get workspace context: Error: connect ECONNREFUSED 127.0.0.1:8000'
    );
  });

  it('normalizes malformed legacy payloads into a complete response shape', async () => {
    axiosState.client.post.mockResolvedValueOnce({
      data: {
        id: 'request-1',
        raw_prompt: 'trim me',
        best_prompt: 'trimmed',
        model_info: { provider: 'provider-x', model: 'model-y' },
        cost_estimate: {
          estimated_input_tokens: 12,
          estimated_output_tokens: 3,
          estimated_total_tokens: 15,
          estimated_cost_usd: 0.42,
          service_usage: { prompt_tokens: 10, completion_tokens: 2, total_tokens: 12, cost_usd: 0.33 },
        },
        analysis: { complexity_level: 'advanced' },
      },
    });

    const result = await apiService.analyzePrompt({ prompt: 'trim me' });

    expect(result).toMatchObject({
      id: 'request-1',
      request_id: 'request-1',
      trace_id: 'request-1',
      original_prompt: 'trim me',
      optimized_prompt: 'trimmed',
      selected_model: 'model-y',
      selected_provider: 'provider-x',
      token_usage: {
        input_tokens: 10,
        output_tokens: 2,
        total_tokens: 12,
      },
      cost: {
        estimated_cost_usd: 0.42,
        actual_cost_usd: 0.33,
      },
      complexity: 'advanced',
    });
  });
});
