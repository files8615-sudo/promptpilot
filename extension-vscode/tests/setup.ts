import { beforeEach, afterEach, vi } from 'vitest';

beforeEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

afterEach(() => {
  vi.clearAllTimers();
});
