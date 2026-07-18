/**
 * pipeline/ContextCache.ts
 * ─────────────────────────
 * Context Cache & Reuse Engine
 *
 * Implements semantic/prefix matching for developers queries to reuse
 * cached repository graphs, context selections, and compression plans.
 * If today's query is "Refresh Token" and yesterday's was "JWT", it reuses
 * 90% of the files to avoid graph scans.
 */
import { logStructured } from '../utils/logger';
import type { ContextPlan } from './ContextEngine';
import type { IntentManifest } from './IntentEngine';

export interface CacheEntry {
  rawPrompt: string;
  intent: IntentManifest;
  contextPlan: ContextPlan;
  timestamp: number;
}

export class ContextCache {
  private _entries: CacheEntry[] = [];
  private readonly _maxEntries = 100;

  /** Add run to cache */
  set(rawPrompt: string, intent: IntentManifest, contextPlan: ContextPlan): void {
    // Evict oldest if full
    if (this._entries.length >= this._maxEntries) {
      this._entries.shift();
    }
    this._entries.push({
      rawPrompt,
      intent,
      contextPlan,
      timestamp: Date.now(),
    });
    logStructured('info', 'context-cache', 'cached new context configuration');
  }

  /**
   * Tries to find a similar cached run.
   * Compares entities, domain, and prompt keyword intersection.
   */
  findSimilar(prompt: string, intent: IntentManifest): CacheEntry | null {
    const queryWords = this._extractKeywords(prompt);
    if (queryWords.size === 0) { return null; }

    let bestEntry: CacheEntry | null = null;
    let maxMatchScore = 0;

    for (const entry of this._entries) {
      let score = 0;

      // 1. Same Intent Type gets bonus
      if (entry.intent.type === intent.type) {
        score += 2.0;
      }

      // 2. Domain similarity
      if (entry.intent.domain && intent.domain && entry.intent.domain === intent.domain) {
        score += 3.0;
      }

      // 3. Match entities
      const matchEntities = entry.intent.entities.filter(e => intent.entities.includes(e));
      score += matchEntities.length * 4.0;

      // 4. Word intersection
      const entryWords = this._extractKeywords(entry.rawPrompt);
      const intersection = [...queryWords].filter(w => entryWords.has(w));
      score += intersection.length * 0.5;

      // Filter: must meet a minimum relevance score
      if (score > 4.5 && score > maxMatchScore) {
        maxMatchScore = score;
        bestEntry = entry;
      }
    }

    if (bestEntry) {
      logStructured('info', 'context-cache', 'cache hit: found similar context configuration', {
        previousPrompt: bestEntry.rawPrompt.slice(0, 50),
        matchScore: maxMatchScore,
      });
    }

    return bestEntry;
  }

  private _extractKeywords(text: string): Set<string> {
    const stopwords = new Set(['the', 'and', 'a', 'to', 'for', 'in', 'of', 'is', 'it', 'on', 'with', 'this', 'that', 'how', 'do', 'i', 'my']);
    const clean = text.toLowerCase().replace(/[^a-z0-9\s]/g, ' ');
    const words = clean.split(/\s+/).filter(w => w.length > 2 && !stopwords.has(w));
    return new Set(words);
  }
}

/** Singleton */
export const contextCache = new ContextCache();
