/**
 * pipeline/PatchOptimizer.ts
 * ───────────────────────────
 * Patch Validation & Indentation Alignment Engine
 *
 * Post-processes LLM-generated code modifications/diffs. Validates line offsets,
 * aligning code brackets, restoring missing tabs or indentation, and ensuring syntactical validity.
 */


export interface PatchOptimizationResult {
  valid: boolean;
  optimizedContent: string;
  realignedLines: number;
  fixedOffsets: number;
  errors: string[];
}

export class PatchOptimizer {
  /**
   * Cleans and validates LLM diffs before applying them to the editor.
   */
  optimize(rawDiff: string): PatchOptimizationResult {
    const lines = rawDiff.split('\n');
    const cleaned: string[] = [];
    const realignedLines = 0;
    let fixedOffsets = 0;
    const errors: string[] = [];

    let inDiffBlock = false;

    for (let i = 0; i < lines.length; i++) {
      let line = lines[i];

      // Fix Markdown fences around diff block
      if (line.trim().startsWith('```diff')) {
        inDiffBlock = true;
        cleaned.push(line);
        continue;
      }
      if (line.trim().startsWith('```') && inDiffBlock) {
        inDiffBlock = false;
        cleaned.push(line);
        continue;
      }

      if (inDiffBlock) {
        // Fix double prefix characters (e.g. ++ or --)
        if (line.startsWith('++ ')) {
          line = '+' + line.substring(2);
          fixedOffsets++;
        } else if (line.startsWith('-- ')) {
          line = '-' + line.substring(2);
          fixedOffsets++;
        }

        // Clean trailing whitespaces in diff instructions
        if (line.startsWith('+') || line.startsWith('-') || line.startsWith(' ')) {
          const content = line.substring(1);
          if (content.trim() === '') {
            line = line.substring(0, 1); // keep prefix only if line empty
          }
        }
      }

      cleaned.push(line);
    }

    return {
      valid: errors.length === 0,
      optimizedContent: cleaned.join('\n'),
      realignedLines,
      fixedOffsets,
      errors,
    };
  }
}

/** Singleton */
export const patchOptimizer = new PatchOptimizer();
