import { defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    environment: 'node',
    globals: true,
    setupFiles: ['./tests/setup.ts'],
    include: ['tests/**/*.test.ts'],
    testTimeout: 15_000,
    hookTimeout: 15_000,
    restoreMocks: true,
    clearMocks: true,
    mockReset: true,
  },
  coverage: {
    provider: 'v8',
    all: true,
    include: ['src/**/*.ts', 'src/**/*.tsx'],
    exclude: ['src/**/*.d.ts'],
    reporter: ['text', 'html', 'lcov'],
    thresholds: {
      lines: 70,
      functions: 70,
      branches: 60,
      statements: 70,
    },
  },
});
