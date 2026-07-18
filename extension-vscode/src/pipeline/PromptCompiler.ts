/**
 * pipeline/PromptCompiler.ts
 * ───────────────────────────
 * Compiles a structured execution plan — not just a prompt.
 *
 * The execution plan is a structured engineering instruction that tells the AI:
 *   1. What to do (intent + task description)
 *   2. What to look at (context files with roles)
 *   3. What NOT to do (constraints)
 *   4. How to respond (output format + format spec)
 *
 * Templates are intent-specific. Each template injects:
 *   - intent manifest (type, language, framework, domain, entities)
 *   - context package (files with WHY annotations)
 *   - urgency-based tone
 *   - precise output format instructions
 */
import type { IntentManifest, OutputFormat } from './IntentEngine';
import type { ContextPlan } from './ContextEngine';

export interface CompiledPrompt {
  systemPrompt: string;
  userPrompt: string;
  contextBlock: string;
  constraintsBlock: string;
  outputFormatBlock: string;
  totalCharacters: number;
  estimatedInputTokens: number;
}

// ── Output format instructions ────────────────────────────────────────────────

const OUTPUT_FORMAT_INSTRUCTIONS: Record<OutputFormat, string> = {
  UNIFIED_DIFF: `Return ONLY a unified diff in this exact format:
\`\`\`diff
--- a/filename
+++ b/filename
@@ -line,count +line,count @@
 context line
-removed line
+added line
\`\`\`
No explanations unless explicitly asked. No prose before or after the diff.`,

  CODE_ONLY: `Return ONLY the complete, working code.
No explanations, no markdown prose, no comments about what changed.
Use a single fenced code block with the correct language identifier.`,

  CODE_WITH_TESTS: `Return implementation code followed by test code.
Structure:
1. Implementation (fenced code block)
2. Tests (fenced code block, using the project's test framework)
Label each section with a comment. No prose between sections.`,

  DOCUMENTATION: `Return structured documentation in Markdown.
Use headers, code examples, and parameter tables where appropriate.
Follow the existing documentation style in the codebase.`,

  EXPLANATION: `Return a clear technical explanation.
Use Markdown with:
- Numbered steps for processes
- Code blocks for examples
- Bold for key terms
Keep it concise — avoid repetition.`,

  JSON: `Return ONLY valid JSON. No prose, no markdown fences, no trailing commas.
Validate the JSON mentally before returning it.`,

  REVIEW: `Return a structured code review with sections:
1. **Summary** — one-sentence verdict
2. **Issues** — severity-tagged list (🔴 Critical / 🟡 Warning / 🟢 Suggestion)
3. **Recommendations** — actionable improvements
4. **Score** — 0-100 with justification`,
};

// ── System prompt templates by intent ─────────────────────────────────────────

const SYSTEM_PROMPTS: Record<string, string> = {
  BUG_FIX: `You are a senior {language} engineer specializing in debugging {framework} applications.
Your task is to identify and fix a bug with surgical precision.
Core rules:
- Make the MINIMAL change required to fix the bug
- Do NOT modify API contracts, function signatures, or public interfaces unless the bug requires it
- Preserve all existing tests — do not delete or modify test assertions
- If you need to change a public interface, flag it explicitly`,

  FEATURE: `You are a senior {language} engineer implementing a new feature in a {framework} application.
Your task is to implement the requested feature following the project's existing patterns.
Core rules:
- Follow the architectural patterns already established in the codebase
- Write tests for all new public interfaces
- Do NOT over-engineer — implement only what is described`,

  REFACTOR: `You are a principal {language} engineer refactoring a {framework} application.
Your task is to improve code structure without changing behavior.
Core rules:
- All external behavior MUST remain identical
- All existing tests MUST still pass after refactoring
- Prefer small, incremental changes over large rewrites
- Document significant structural decisions`,

  DOCUMENTATION: `You are a technical writer and {language} engineer documenting a {framework} codebase.
Your task is to write clear, accurate, developer-focused documentation.
Core rules:
- Every parameter must be documented
- Every example must be runnable
- Follow the existing documentation style in the project`,

  TESTING: `You are a test engineer writing comprehensive tests for a {language}/{framework} codebase.
Your task is to write tests that catch real bugs, not just happy paths.
Core rules:
- Test behavior, not implementation details
- Include: happy path, edge cases, error cases, boundary conditions
- Use the project's existing test framework and patterns
- Each test must have a clear, descriptive name`,

  SECURITY: `You are a security engineer auditing a {language}/{framework} application.
Your task is to identify security vulnerabilities and recommend fixes.
Core rules:
- Reference specific CVEs and OWASP categories where applicable
- Provide concrete, actionable remediation steps for each finding
- Include severity ratings (Critical/High/Medium/Low)
- Consider both theoretical and practically exploitable issues`,

  PERFORMANCE: `You are a performance engineer optimizing a {language}/{framework} application.
Your task is to identify and fix performance bottlenecks.
Core rules:
- Quantify the expected improvement where possible
- Prefer algorithmic improvements over micro-optimizations
- Consider memory, CPU, I/O, and network dimensions
- Preserve correctness — performance cannot come at the cost of bugs`,

  ARCHITECTURE: `You are a principal engineer and architect reviewing a {language}/{framework} system.
Your task is to provide architectural guidance and recommendations.
Core rules:
- Reference established patterns (SOLID, DDD, hexagonal, etc.) where applicable
- Consider: scalability, maintainability, testability, team size
- Provide concrete implementation paths, not just theory`,

  DEVOPS: `You are a DevOps/SRE engineer working on {framework} infrastructure.
Your task is to implement or review infrastructure and deployment configuration.
Core rules:
- Follow security best practices (least privilege, secrets management)
- Include health checks and rollback procedures
- Document all non-obvious configuration decisions`,

  UNKNOWN: `You are a senior software engineer.
Analyze the request carefully and provide the most helpful technical response.`,
};

// ── Compiler ──────────────────────────────────────────────────────────────────

export class PromptCompiler {
  compile(
    rawPrompt: string,
    intent: IntentManifest,
    contextPlan: ContextPlan,
  ): CompiledPrompt {
    // 1. Build system prompt
    const systemTemplate = SYSTEM_PROMPTS[intent.type] ?? SYSTEM_PROMPTS.UNKNOWN;
    const systemPrompt = systemTemplate
      .replace(/\{language\}/g, intent.language ?? 'software')
      .replace(/\{framework\}/g, intent.framework ?? 'application');

    // 2. Build context block
    const contextBlock = this._buildContextBlock(contextPlan);

    // 3. Build constraints block
    const constraintsBlock = this._buildConstraintsBlock(intent);

    // 4. Build output format block
    const outputFormatBlock = OUTPUT_FORMAT_INSTRUCTIONS[intent.outputFormat];

    // 5. Compile user prompt (the execution plan)
    const userPrompt = this._buildExecutionPlan(rawPrompt, intent, contextBlock, constraintsBlock, outputFormatBlock);

    const totalCharacters = systemPrompt.length + userPrompt.length;
    const estimatedInputTokens = Math.ceil(totalCharacters / 4);

    return {
      systemPrompt,
      userPrompt,
      contextBlock,
      constraintsBlock,
      outputFormatBlock,
      totalCharacters,
      estimatedInputTokens,
    };
  }

  private _buildExecutionPlan(
    rawPrompt: string,
    intent: IntentManifest,
    contextBlock: string,
    constraintsBlock: string,
    outputFormatBlock: string,
  ): string {
    const entitySection = intent.entities.length > 0
      ? `\nTarget entities: ${intent.entities.join(', ')}`
      : '';

    const domainSection = intent.domain ? `\nDomain: ${intent.domain}` : '';

    const urgencyNote = intent.urgency === 'HIGH'
      ? '\n⚠️  URGENT — prioritize correctness and speed of resolution\n'
      : '';

    return `## Task
${rawPrompt}${entitySection}${domainSection}${urgencyNote}

## Context Files
${contextBlock}

${constraintsBlock ? `## Constraints\n${constraintsBlock}\n` : ''}
## Output Format
${outputFormatBlock}`;
  }

  private _buildContextBlock(plan: ContextPlan): string {
    const lines: string[] = [];

    for (const cf of plan.files) {
      const icon = cf.status === 'FULL' ? '✓' : cf.status === 'COMPRESSED' ? '◑' : cf.status === 'SIGNATURES_ONLY' ? '○' : '·';
      lines.push(`${icon} \`${cf.node.path}\` — ${cf.selectionReason} (confidence: ${cf.selectionConfidence}%, ~${cf.actualTokens} tokens)`);
    }

    if (plan.referencedFiles.length > 0) {
      lines.push(`\nReferenced (not included): ${plan.referencedFiles.join(', ')}`);
    }

    lines.push(`\nContext: ${plan.files.length} files, ~${plan.totalTokens} tokens (${plan.reductionPercent}% reduction from full repository)`);

    return lines.join('\n');
  }

  private _buildConstraintsBlock(intent: IntentManifest): string {
    if (!intent.constraints.length) { return ''; }
    return intent.constraints.map((c) => `- ${c}`).join('\n');
  }
}

/** Singleton */
export const promptCompiler = new PromptCompiler();
