/**
 * pipeline/RepositoryIndex.ts
 * ────────────────────────────
 * Repository Index Facade
 *
 * Exposes explicit status and search endpoints for the SQLite/JSON local index database.
 */
import { repositoryIntelligence } from './RepositoryIntelligence';
import { SymbolEntry } from './RepositoryIndexDb';

export interface IndexStatus {
  fileCount: number;
  symbolCount: number;
  lastIndexedAt: number;
}

export class RepositoryIndex {
  /** Get current statistics of the database index */
  getStatus(): IndexStatus {
    const db = repositoryIntelligence.getDb();
    const allFiles = db.getAllFiles();
    const symbolCount = db.getSymbolKeys().length;

    return {
      fileCount: allFiles.length,
      symbolCount,
      lastIndexedAt: repositoryIntelligence.getGraph().indexedAt,
    };
  }

  /**
   * Fast symbol lookup to return the path and line of matches
   */
  findSymbols(query: string): SymbolEntry[] {
    return repositoryIntelligence.getDb().findSymbols(query);
  }
}

/** Singleton */
export const repositoryIndex = new RepositoryIndex();
