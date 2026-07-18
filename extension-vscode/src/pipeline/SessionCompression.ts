/**
 * pipeline/SessionCompression.ts
 * ───────────────────────────────
 * Chat Conversation Session Pruner
 *
 * Shrinks historical conversation context inside the prompt by summarizing
 * older messages while maintaining the core developer intents and latest prompts.
 */
import { logStructured } from '../utils/logger';

export interface ChatMessage {
  role: 'user' | 'assistant' | 'system';
  content: string;
}

export class SessionCompression {
  /**
   * Compresses the conversation history to fit a target token budget.
   */
  compress(history: ChatMessage[], targetLimit: number): ChatMessage[] {
    const totalEstimate = history.reduce((sum, m) => sum + Math.ceil(m.content.length / 4), 0);
    if (totalEstimate <= targetLimit) {
      return history; // No compression needed
    }

    logStructured('info', 'session-compress', `compressing session history: ${totalEstimate} -> ${targetLimit} tokens`);

    const result: ChatMessage[] = [];
    const count = history.length;

    // Keep system prompt and latest 3 messages unchanged
    const keepThreshold = Math.max(1, count - 3);

    for (let i = 0; i < count; i++) {
      const msg = history[i];
      if (msg.role === 'system' || i >= keepThreshold) {
        result.push(msg);
      } else {
        // Compress middle messages to structural summaries to save tokens
        const compressedContent = this._summarizeContent(msg.content, msg.role);
        result.push({
          role: msg.role,
          content: compressedContent,
        });
      }
    }

    return result;
  }

  private _summarizeContent(content: string, role: string): string {
    const lines = content.split('\n');
    if (lines.length <= 4) { return content; }

    const summaryParts: string[] = [];
    summaryParts.push(`[Pruned ${role} message:`);

    // Capture code blocks, files mentioned, or key tasks
    const files = content.match(/\b[a-zA-Z0-9_\-./]+\.[a-zA-Z0-9_]+\b/g);
    if (files && files.length > 0) {
      summaryParts.push(` - Files referenced: ${Array.from(new Set(files)).slice(0, 4).join(', ')}`);
    }

    const firstLine = lines[0].trim();
    if (firstLine) {
      summaryParts.push(` - Summary: ${firstLine.slice(0, 80)}...`);
    }

    summaryParts.push(']');
    return summaryParts.join('\n');
  }
}

/** Singleton */
export const sessionCompression = new SessionCompression();
