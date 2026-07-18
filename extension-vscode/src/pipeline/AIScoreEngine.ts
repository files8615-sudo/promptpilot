/**
 * pipeline/AIScoreEngine.ts
 * ──────────────────────────
 * Prompt Quality Score & Optimization Grading Engine
 *
 * Scans user prompts for inefficiencies, excessive phrasing, redundant context,
 * and duplicates. Produces a detailed Prompt Quality Scorecard.
 */
export interface ScorecardIssue {
  severity: 'high' | 'medium' | 'low';
  title: string;
  description: string;
}

export interface Scorecard {
  scorePercent: number; // 0-100
  issues: ScorecardIssue[];
  optimizationNotes: string[];
}

export class AIScoreEngine {
  calculateScore(prompt: string): Scorecard {
    const issues: ScorecardIssue[] = [];
    const notes: string[] = [];
    let score = 100;

    const lower = prompt.toLowerCase();

    // 1. Check for redundant boilerplate prose
    const boilerplateWords = ['please do this', 'kindly refactor', 'help me fix', 'write code to', 'can you please'];
    const boilerplateHits = boilerplateWords.filter(w => lower.includes(w));
    if (boilerplateHits.length > 1) {
      score -= 10;
      issues.push({
        severity: 'low',
        title: 'Polite Boilerplate Detected',
        description: `Found ${boilerplateHits.length} conversational filler phrases. Stripping these saves tokens without losing instructions.`,
      });
      notes.push('Remove polite conversational fillers like "please" or "kindly".');
    }

    // 2. Check for duplicate commands
    const lines = lower.split('\n').map(l => l.trim()).filter(l => l.length > 0);
    const duplicates = lines.filter((item, index) => lines.indexOf(item) !== index);
    if (duplicates.length > 0) {
      score -= 15;
      issues.push({
        severity: 'medium',
        title: 'Duplicate Instructions',
        description: `Found duplicated command lines: "${duplicates[0].substring(0, 40)}...". Removing duplicates prevents LLM confusion.`,
      });
      notes.push('Deduplicate repeat instructions in the prompt body.');
    }

    // 3. Prompt length penalty without structure
    if (prompt.length > 2000 && !prompt.includes('\n')) {
      score -= 15;
      issues.push({
        severity: 'medium',
        title: 'Lacks structural layout',
        description: 'Prompt is very long but doesn\'t contain line breaks. Hard to read for the compiler and parser.',
      });
      notes.push('Use linebreaks and bullet points to organize complex prompts.');
    }

    // 4. Missing precise bounds/constraints
    if (!lower.includes('only') && !lower.includes('don\'t') && !lower.includes('do not') && !lower.includes('diff')) {
      score -= 10;
      issues.push({
        severity: 'low',
        title: 'Ambiguous Output Constraints',
        description: 'No boundary constraints specified. The LLM might output excessive explanation prose.',
      });
      notes.push('Specify output restrictions (e.g., "Return code only", "unified diff only").');
    }

    return {
      scorePercent: Math.max(20, score),
      issues,
      optimizationNotes: notes,
    };
  }
}

/** Singleton */
export const aiScoreEngine = new AIScoreEngine();
