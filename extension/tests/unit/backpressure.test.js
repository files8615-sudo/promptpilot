/**
 * tests/backpressure.test.js — Backpressure Queue Unit Tests
 * ===========================================================
 * Tests:
 *   - Events are buffered and flushed in batches
 *   - Queue depth limit enforced (MAX=500)
 *   - Oldest events dropped when buffer is full (graceful drop policy)
 *   - Flush handler receives the full batch atomically
 *   - Multiple flush handlers all receive events
 *   - stats() reports accurate buffered/dropped counts
 *   - stop() halts the flush timer
 */

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

// ── Mock rAF (not available in Node) ─────────────────────────────────────────
let rafCallback = null;
globalThis.requestAnimationFrame = vi.fn(cb => { rafCallback = cb; return 1; });
globalThis.cancelAnimationFrame  = vi.fn(() => { rafCallback = null; });

// ── Import ────────────────────────────────────────────────────────────────────
// Each test creates its own queue instance to avoid state leakage
async function makeQueue() {
  vi.resetModules();
  const mod = await import('../../src/backpressure.js');
  return mod.eventQueue;
}

// ── Tests ─────────────────────────────────────────────────────────────────────
describe('BackpressureQueue', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.clearAllMocks();
    rafCallback = null;
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('buffers events and delivers them on flush()', async () => {
    const queue   = await makeQueue();
    const received = [];
    queue.onFlush(batch => received.push(...batch));

    queue.push({ type: 'roi.updated', value: 42 });
    queue.push({ type: 'sync_state', state: 'live' });
    queue.flush();

    expect(received).toHaveLength(2);
    expect(received[0].type).toBe('roi.updated');
    expect(received[1].type).toBe('sync_state');
    queue.stop();
  });

  it('delivers events atomically — no partial batches', async () => {
    const queue   = await makeQueue();
    const batches = [];
    queue.onFlush(batch => batches.push([...batch]));

    for (let i = 0; i < 5; i++) queue.push({ id: i });
    queue.flush();

    expect(batches).toHaveLength(1);
    expect(batches[0]).toHaveLength(5);
    queue.stop();
  });

  it('reports correct stats', async () => {
    const queue = await makeQueue();
    queue.push({ a: 1 });
    queue.push({ b: 2 });
    expect(queue.stats().buffered).toBe(2);
    expect(queue.stats().dropped).toBe(0);
    queue.stop();
  });

  it('drops oldest event when MAX_QUEUE_DEPTH is exceeded', async () => {
    const queue   = await makeQueue();
    const received = [];
    queue.onFlush(batch => received.push(...batch));

    // Fill to max (500)
    for (let i = 0; i < 500; i++) queue.push({ id: i });
    // Push one more — should drop event id=0
    queue.push({ id: 500 });
    queue.flush();

    expect(queue.stats().dropped).toBe(1);
    expect(received.find(e => e.id === 0)).toBeUndefined();
    expect(received.find(e => e.id === 500)).toBeDefined();
    queue.stop();
  });

  it('delivers to multiple flush handlers', async () => {
    const queue    = await makeQueue();
    const handler1 = vi.fn();
    const handler2 = vi.fn();
    queue.onFlush(handler1);
    queue.onFlush(handler2);
    queue.push({ x: 1 });
    queue.flush();

    expect(handler1).toHaveBeenCalledOnce();
    expect(handler2).toHaveBeenCalledOnce();
    queue.stop();
  });

  it('unsubscribing a handler stops it from receiving events', async () => {
    const queue    = await makeQueue();
    const handler  = vi.fn();
    const unsub    = queue.onFlush(handler);
    queue.push({ y: 1 });
    unsub();
    queue.flush();
    expect(handler).not.toHaveBeenCalled();
    queue.stop();
  });
});
