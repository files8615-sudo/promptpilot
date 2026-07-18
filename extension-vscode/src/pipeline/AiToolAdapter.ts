/**
 * pipeline/AiToolAdapter.ts
 * ──────────────────────────
 * Multi-AI Tool Compiler Adapter
 *
 * Tailors prompt layout, XML delimiters, unified diff rules, and token caps
 * to match target AI tools (Claude Code, Cursor, Cline, Copilot, Aider, etc.).
 */
export type AiToolKey = 'CLAUDE_CODE' | 'CURSOR' | 'CONTINUE' | 'CLINE' | 'COPILOT' | 'AIDER' | 'GEMINI_CLI';

export interface AdaptedPrompt {
  systemPrompt: string;
  userPrompt: string;
  tokenCeiling: number;
}

export class AiToolAdapter {
  adapt(
    systemPrompt: string,
    userPrompt: string,
    tool: AiToolKey
  ): AdaptedPrompt {
    let tokenCeiling = 100_000;
    let adaptedSystem = systemPrompt;
    let adaptedUser = userPrompt;

    switch (tool) {
      case 'CLAUDE_CODE':
        tokenCeiling = 200_000;
        adaptedSystem += '\nReturn concise instructions. Prefer unified diff patches over complete code rewrites.';
        break;
      case 'CURSOR':
        tokenCeiling = 32_000;
        adaptedSystem += '\nFormat file modifications inside Cursor custom edit structures.';
        break;
      case 'AIDER':
        tokenCeiling = 60_000;
        adaptedUser += '\nEnsure to return modification instructions as search-and-replace blocks.';
        break;
      case 'CLINE':
        tokenCeiling = 120_000;
        adaptedSystem += '\nProvide structural commands and details suitable for agentic execution loops.';
        break;
      case 'COPILOT':
        tokenCeiling = 8_000; // stricter context constraints
        adaptedUser = `[Copilot mode] ${userPrompt}`.slice(0, 32_000);
        break;
    }

    return {
      systemPrompt: adaptedSystem,
      userPrompt: adaptedUser,
      tokenCeiling,
    };
  }
}

/** Singleton */
export const aiToolAdapter = new AiToolAdapter();
