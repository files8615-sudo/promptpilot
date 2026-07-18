/**
 * pipeline/SymbolGraph.ts
 * ────────────────────────
 * Semantic Symbol Index & Dependency Graph
 *
 * Implements fine-grained indexing of code blocks, parsing functions,
 * classes, routes, interfaces, tests, decorators, SQL models, and React components.
 * Matches user query intent directly to symbols without scanning files.
 */
import type { SymbolEntry } from './RepositoryIndexDb';

const PARSERS: Array<{
  kind: SymbolEntry['kind'];
  pattern: RegExp;
}> = [
  // 1. React Components (e.g., function AppContent() or const MyView = () =>)
  {
    kind: 'react_component',
    pattern: /\b(?:export\s+default\s+|export\s+)?function\s+([A-Z][a-zA-Z0-9]+)\b|const\s+([A-Z][a-zA-Z0-9]+)\s*=\s*(?:\([^)]*\)|[a-zA-Z0-9_]+)\s*=>/g,
  },
  // 2. API Endpoints / Routes (e.g., router.get("/v1/pipeline", ...) or @app.post("/login"))
  {
    kind: 'route',
    pattern: /(?:router|app|blueprint)\.(?:get|post|put|delete|patch|options|head)\s*\(\s*['"]([^'"]+)['"]|@(?:app|router)\.(?:get|post|put|delete|patch)\s*\(\s*['"]([^'"]+)['"]/g,
  },
  // 3. Decorators (e.g., @Controller, @Injectable, @app.get)
  {
    kind: 'decorator',
    pattern: /@([a-zA-Z0-9_.]+)(?:\(.*\))?/g,
  },
  // 4. SQL Models (e.g., class UserORM(Base): or class Product(db.Model):)
  {
    kind: 'sql_model',
    pattern: /\bclass\s+([a-zA-Z0-9_]+)\s*\(\s*(?:Base|models\.Model|db\.Model|DeclarativeBase)[^)]*\)/g,
  },
  // 5. Tests (e.g., describe("auth", ...) or test("verify token", ...) or def test_auth():)
  {
    kind: 'test',
    pattern: /\b(?:describe|test|it|specify)\s*\(\s*['"]([^'"]+)['"]|def\s+(test_[a-zA-Z0-9_]+)\b/g,
  },
  // 6. Interfaces / Types / Structs
  {
    kind: 'interface',
    pattern: /\b(?:interface|type|struct|trait)\s+([a-zA-Z0-9_]+)\b/g,
  },
  // 7. Classes
  {
    kind: 'class',
    pattern: /\bclass\s+([a-zA-Z0-9_]+)\b/g,
  },
  // 8. Functions (e.g., def login() or function verify() or async fn verify())
  {
    kind: 'function',
    pattern: /\b(?:def|function|fn)\s+([a-zA-Z0-9_]+)\b/g,
  },
];

export class SymbolGraph {
  /**
   * Parse a file content line by line and extract code symbols
   */
  parseSymbols(filePath: string, content: string): SymbolEntry[] {
    const symbols: SymbolEntry[] = [];
    const lines = content.split('\n');

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      const trimmed = line.trim();

      // Skip comment/blank lines quickly to avoid false regex matches
      if (trimmed.startsWith('//') || trimmed.startsWith('#') || trimmed.startsWith('*') || !trimmed) {
        continue;
      }

      for (const parser of PARSERS) {
        // Reset lastIndex for global regexp
        parser.pattern.lastIndex = 0;
        let match: RegExpExecArray | null;

        while ((match = parser.pattern.exec(line)) !== null) {
          // Find the non-null captured name group
          const name = match.slice(1).find(val => !!val);
          if (name && name.length > 2) {
            // Avoid duplicate symbols on the same line
            if (!symbols.some(s => s.name === name && s.kind === parser.kind)) {
              symbols.push({
                name,
                kind: parser.kind,
                filePath,
                line: i + 1,
              });
            }
          }
        }
      }
    }

    return symbols;
  }
}

/** Singleton */
export const symbolGraph = new SymbolGraph();
