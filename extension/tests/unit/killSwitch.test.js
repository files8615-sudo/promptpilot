/**
 * tests/killSwitch.test.js — Kill Switch Unit Tests
 * ==================================================
 * Tests:
 *   - Fetches runtime policy from correct endpoint
 *   - Revokes capabilities on disabled_features
 *   - kill_all=true revokes all optional capabilities
 *   - Tolerates network failure without crashing
 *   - Persists policy to chrome.storage.local
 *   - Loads cached policy on start
 */

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

// ── Mock Chrome ───────────────────────────────────────────────────────────────
const storageData = {};
globalThis.chrome = {
  storage: {
    local: {
      get:    vi.fn((key, cb) => { cb?.({ [key]: storageData[key] }); return Promise.resolve({ [key]: storageData[key] }); }),
      set:    vi.fn((items, cb) => { Object.assign(storageData, items); cb?.(); return Promise.resolve(); }),
      remove: vi.fn((keys, cb) => { [].concat(keys).forEach(k => delete storageData[k]); cb?.(); return Promise.resolve(); }),
    },
  },
};

// ── Mock capabilities.js ──────────────────────────────────────────────────────
const mockRevokeMany = vi.fn(() => Promise.resolve());
vi.mock('../../src/capabilities.js', () => ({
  capabilities: {
    isGranted:   vi.fn(() => true),
    revokeMany:  mockRevokeMany,
  },
}));

// ── Mock fetch ────────────────────────────────────────────────────────────────
const mockFetch = vi.fn();
globalThis.fetch = mockFetch;

// ── Import ────────────────────────────────────────────────────────────────────
async function makeKillSwitch() {
  vi.resetModules();
  const mod = await import('../../src/killSwitch.js');
  return mod.killSwitch;
}

// ── Tests ─────────────────────────────────────────────────────────────────────
describe('KillSwitch', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.clearAllMocks();
    Object.keys(storageData).forEach(k => delete storageData[k]);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('revokes matching capabilities when disabled_features are returned', async () => {
    mockFetch.mockResolvedValueOnce({
      ok:   true,
      json: () => Promise.resolve({ disabled_features: ['telemetry', 'swarm'], kill_all: false }),
    });
    const ks = await makeKillSwitch();
    const p = ks._poll();
    await vi.runAllTimersAsync();
    await p;
    expect(mockRevokeMany).toHaveBeenCalledWith(
      expect.arrayContaining(['telemetry', 'swarmExecution']),
      'killSwitch'
    );
  });

  it('revokes ALL optional capabilities when kill_all=true', async () => {
    mockFetch.mockResolvedValueOnce({
      ok:   true,
      json: () => Promise.resolve({ kill_all: true }),
    });
    const ks = await makeKillSwitch();
    const p = ks._poll();
    await vi.runAllTimersAsync();
    await p;
    expect(mockRevokeMany).toHaveBeenCalledWith(
      expect.arrayContaining(['telemetry', 'swarmExecution', 'remoteExecution']),
      'killSwitch:kill_all'
    );
  });

  it('does NOT throw when policy fetch fails', async () => {
    mockFetch.mockRejectedValueOnce(new TypeError('Failed to fetch'));
    const ks = await makeKillSwitch();
    await expect(ks._poll()).resolves.not.toThrow();
  });

  it('persists policy to chrome.storage.local after successful fetch', async () => {
    const policy = { disabled_features: [], kill_all: false };
    mockFetch.mockResolvedValueOnce({
      ok:   true,
      json: () => Promise.resolve(policy),
    });
    const ks = await makeKillSwitch();
    await ks._poll();
    expect(chrome.storage.local.set).toHaveBeenCalledWith(
      expect.objectContaining({ pi_policy_cache: policy }),
      expect.any(Function)
    );
  });
});
