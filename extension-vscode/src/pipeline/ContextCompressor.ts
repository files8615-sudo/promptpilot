/**
 * pipeline/ContextCompressor.ts
 * ──────────────────────────────
 * Multi-level context compression engine.
 * Transforms source code into compressed representations while preserving semantics.
 *
 * Compression Levels:
 *   L0 — Original:       Full file text (no compression)
 *   L1 — Clean:          Comments, blank lines, and docstrings removed
 *   L2 — Signatures:     Only function/class/interface signatures kept
 *   L3 — Dependency:     Only import statements and export list
 *   L4 — Architecture:   File path + symbol list only (minimal)
 *
 * Compression Modes (user-selectable):
 *   Maximum Accuracy  → L0-L1  (95-100% token use, highest quality)
 *   Balanced          → L1-L2  (30-60% token use, good quality)
 *   Maximum Savings   → L2-L4  (5-20% token use, structure only)
 */
import type { SelectionStatus } from './ContextEngine';

export type CompressionLevel = 0 | 1 | 2 | 3 | 4;
export type CompressionMode = 'ACCURACY' | 'BALANCED' | 'SAVINGS';

export interface CompressionResult {
  originalTokens: number;
  compressedTokens: number;
  compressionRatio: number;     // 0.0 – 1.0 (1.0 = fully compressed)
  level: CompressionLevel;
  content: string;
}

const MODE_LEVELS: Record<CompressionMode, CompressionLevel> = {
  ACCURACY: 1,
  BALANCED: 2,
  SAVINGS: 3,
};

/** Map from ContextEngine SelectionStatus to compression level */
const STATUS_LEVEL: Record<SelectionStatus, CompressionLevel> = {
  FULL:            0,
  COMPRESSED:      1,
  SIGNATURES_ONLY: 2,
  REFERENCED:      4,
};

export class ContextCompressor {
  private _mode: CompressionMode = 'BALANCED';

  setMode(mode: CompressionMode): void { this._mode = mode; }

  /**
   * Compress file content to target level (respects mode ceiling).
   * Pass `overrideLevel` to force a specific level.
   */
  compress(content: string, status: SelectionStatus, overrideLevel?: CompressionLevel): CompressionResult {
    const targetLevel = overrideLevel ?? Math.max(STATUS_LEVEL[status], MODE_LEVELS[this._mode] - 1) as CompressionLevel;
    const compressed = this._applyLevel(content, targetLevel);
    const originalTokens = Math.ceil(content.length / 4);
    const compressedTokens = Math.ceil(compressed.length / 4);

    return {
      originalTokens,
      compressedTokens,
      compressionRatio: originalTokens > 0 ? 1 - (compressedTokens / originalTokens) : 0,
      level: targetLevel,
      content: compressed,
    };
  }

  private _applyLevel(content: string, level: CompressionLevel): string {
    switch (level) {
      case 0: return content;                       // original
      case 1: return this._level1Clean(content);
      case 2: return this._level2Signatures(content);
      case 3: return this._level3Dependencies(content);
      case 4: return this._level4Architecture(content);
      default: return content;
    }
  }

  // ── Level 1: Remove comments and blank lines ──────────────────────────────

  private _level1Clean(content: string): string {
    return content
      // Remove single-line comments (JS/TS/Go/Rust/Java/C#)
      .replace(/^\s*\/\/.*$/gm, '')
      // Remove block comments /* ... */
      .replace(/\/\*[\s\S]*?\*\//g, '')
      // Remove Python docstrings """..."""
      .replace(/"""[\s\S]*?"""/g, '')
      .replace(/'''[\s\S]*?'''/g, '')
      // Remove Python single-line comments
      .replace(/^\s*#.*$/gm, '')
      // Remove blank lines (3+ consecutive newlines → single)
      .replace(/\n{3,}/g, '\n\n')
      .trim();
  }

  // ── Level 2: Signatures only ──────────────────────────────────────────────
  // Keeps: imports, function signatures, class declarations, interface bodies,
  //        type aliases, constants. Removes: function bodies.

  private _level2Signatures(content: string): string {
    const lines = content.split('\n');
    const result: string[] = [];
    let braceDepth = 0;
    let inSignatureBlock = false;
    let skipBody = false;

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      const trimmed = line.trim();

      // Always keep imports
      if (this._isImportLine(trimmed)) {
        result.push(line);
        continue;
      }

      // Keep type/interface/class declarations
      if (this._isDeclarationLine(trimmed)) {
        result.push(line);
        inSignatureBlock = true;
        braceDepth += (line.match(/\{/g) || []).length;
        braceDepth -= (line.match(/\}/g) || []).length;
        // Single-line declaration
        if (braceDepth <= 0 && trimmed.endsWith(';')) {
          inSignatureBlock = false;
          braceDepth = 0;
        }
        continue;
      }

      // Function / method signatures
      if (this._isFunctionSignature(trimmed)) {
        result.push(line);
        skipBody = true;
        braceDepth += (line.match(/\{/g) || []).length;
        braceDepth -= (line.match(/\}/g) || []).length;
        if (braceDepth <= 0) {
          result.push('  // ...');
          skipBody = false;
          braceDepth = 0;
        }
        continue;
      }

      if (skipBody || inSignatureBlock) {
        braceDepth += (line.match(/\{/g) || []).length;
        braceDepth -= (line.match(/\}/g) || []).length;

        // Closing brace of a function body
        if (braceDepth <= 0 && (trimmed === '}' || trimmed === '};' || trimmed === '},' || trimmed.startsWith('}'))) {
          result.push(line);
          if (skipBody) { skipBody = false; }
          if (inSignatureBlock && braceDepth <= 0) { inSignatureBlock = false; }
          braceDepth = Math.max(0, braceDepth);
        }
        continue;
      }

      // Keep top-level constants, exports, decorators
      if (
        trimmed.startsWith('export ') ||
        trimmed.startsWith('const ') ||
        trimmed.startsWith('@') ||
        trimmed.startsWith('module.exports') ||
        trimmed.startsWith('__all__')
      ) {
        result.push(line);
      }
    }

    return result.join('\n').replace(/\n{3,}/g, '\n\n').trim();
  }

  // ── Level 3: Dependencies only ────────────────────────────────────────────

  private _level3Dependencies(content: string): string {
    const lines = content.split('\n');
    const imports: string[] = [];
    const exports: string[] = [];

    for (const line of lines) {
      const trimmed = line.trim();
      if (this._isImportLine(trimmed)) { imports.push(trimmed); }
      if (this._isExportLine(trimmed)) { exports.push(trimmed); }
    }

    const parts: string[] = [];
    if (imports.length) {
      parts.push('// Dependencies:');
      parts.push(...imports.slice(0, 20));
    }
    if (exports.length) {
      parts.push('\n// Exports:');
      parts.push(...exports.slice(0, 20));
    }
    return parts.join('\n').trim();
  }

  // ── Level 4: Architecture (path + symbols) ────────────────────────────────

  private _level4Architecture(content: string): string {
    const symbolPattern = /(?:export\s+)?(?:class|function|const|interface|type|enum)\s+(\w+)|(?:def|async def|class)\s+(\w+)|(?:func|pub fn)\s+(\w+)/g;
    const symbols: string[] = [];
    let m: RegExpExecArray | null;
    while ((m = symbolPattern.exec(content)) !== null) {
      const sym = m[1] || m[2] || m[3];
      if (sym && !symbols.includes(sym)) { symbols.push(sym); }
    }
    return `// Symbols: ${symbols.slice(0, 30).join(', ')}`;
  }

  // ── Helpers ───────────────────────────────────────────────────────────────

  private _isImportLine(line: string): boolean {
    return (
      line.startsWith('import ') ||
      line.startsWith('from ') ||
      line.startsWith('require(') ||
      line.startsWith('use ') ||          // Rust
      line.startsWith('using ')           // C#
    );
  }

  private _isExportLine(line: string): boolean {
    return (
      line.startsWith('export ') ||
      line.startsWith('module.exports') ||
      line.startsWith('pub fn') ||
      line.startsWith('pub struct') ||
      line.startsWith('pub trait')
    );
  }

  private _isDeclarationLine(line: string): boolean {
    return /^(?:export\s+)?(?:abstract\s+)?(?:class|interface|type|enum|struct|trait)\s+/.test(line) ||
           /^@\w+/.test(line);
  }

  private _isFunctionSignature(line: string): boolean {
    return (
      /^(?:export\s+)?(?:async\s+)?function\s+\w+/.test(line) ||
      /^(?:public|private|protected|static|async)[\s\w]+\(/.test(line) ||
      /^(?:def|async def)\s+\w+\(/.test(line) ||
      /^(?:pub\s+)?(?:async\s+)?fn\s+\w+/.test(line) ||
      /^(?:func|fun)\s+\w+/.test(line) ||
      // Arrow function assigned to const
      /^(?:export\s+)?const\s+\w+\s*=\s*(?:async\s*)?\(/.test(line)
    );
  }
}

/** Singleton */
export const contextCompressor = new ContextCompressor();
