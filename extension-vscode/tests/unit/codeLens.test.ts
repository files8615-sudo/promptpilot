import { describe, expect, it, vi } from 'vitest';

vi.mock('vscode', () => ({
  CodeLens: class {
    constructor(public readonly range: unknown) {}
    command: unknown;
  },
}));

import { AnalysisCodeLensProvider } from '../../src/providers/AnalysisCodeLens';

const provider = new AnalysisCodeLensProvider();

describe('AnalysisCodeLensProvider', () => {
  it('creates a code lens for non-empty documents', () => {
    const document = {
      getText: () => 'const value = 1;',
      lineAt: () => ({ range: { start: 0, end: 0 } }),
    };

    const lenses = provider.provideCodeLenses(document as never, {} as never);
    expect(lenses).toHaveLength(1);

    const resolved = provider.resolveCodeLens(lenses[0], {} as never);
    expect(resolved.command).toMatchObject({
      title: '🚀 Optimize this prompt',
      command: 'universal-ai.optimizeSelection',
      arguments: [],
    });
  });

  it('skips empty documents', () => {
    const document = {
      getText: () => '',
      lineAt: () => ({ range: { start: 0, end: 0 } }),
    };

    const lenses = provider.provideCodeLenses(document as never, {} as never);
    expect(lenses).toHaveLength(0);
  });
});
