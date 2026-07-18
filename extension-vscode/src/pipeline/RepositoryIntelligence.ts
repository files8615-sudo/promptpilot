import * as vscode from 'vscode';
import { logStructured } from '../utils/logger';
import type { IntentManifest } from './IntentEngine';
import { RepositoryIndexDb } from './RepositoryIndexDb';
import { symbolGraph } from './SymbolGraph';

export interface FileNode {
  path: string;           // workspace-relative path
  imports: string[];      // files this file imports
  importedBy: string[];   // files that import this file
  symbols: string[];      // exported function/class/interface names
  lastModified: number;   // ms timestamp (from git/fs stat)
  tokenEstimate: number;  // approximate token count
  relevanceScore: number; // 0.0 – 1.0 (computed per request)
  selectionReason?: string;
  selectionConfidence?: number;
}

export interface RepoGraph {
  nodes: Map<string, FileNode>;
  indexedAt: number;
  fileCount: number;
}

const SKIP_EXTENSIONS = new Set([
  '.png', '.jpg', '.jpeg', '.gif', '.svg', '.ico', '.woff', '.woff2',
  '.ttf', '.eot', '.mp4', '.mp3', '.pdf', '.zip', '.lock',
]);

const SKIP_DIRS = ['node_modules', '.git', 'dist', 'out', 'build', 'coverage', '__pycache__', '.venv', 'venv'];

export class RepositoryIntelligence implements vscode.Disposable {
  private _db!: RepositoryIndexDb;
  private _graph: RepoGraph = { nodes: new Map(), indexedAt: 0, fileCount: 0 };
  private _disposables: vscode.Disposable[] = [];
  private _indexing = false;
  private _dirtyFiles = new Set<string>();
  private _debounceTimer: ReturnType<typeof setTimeout> | null = null;
  private _initialized = false;

  async initialize(context?: vscode.ExtensionContext): Promise<void> {
    if (this._initialized) { return; }
    this._db = new RepositoryIndexDb(context);
    const folders = vscode.workspace.workspaceFolders;
    const projectPath = folders?.length ? folders[0].uri.fsPath : 'default';

    logStructured('info', 'repo-intel', 'starting repository index DB load');
    const loaded = await this._db.load(projectPath);

    if (loaded) {
      // Reconstruct graph nodes from database
      const nodes = new Map<string, FileNode>();
      for (const entry of this._db.getAllFiles()) {
        const fileSymbols = this._db.findSymbols(entry.path).map(s => s.name);
        nodes.set(entry.path, {
          path: entry.path,
          imports: entry.imports,
          importedBy: entry.importedBy,
          symbols: fileSymbols,
          lastModified: entry.mtime,
          tokenEstimate: entry.tokenEstimate,
          relevanceScore: 0,
        });
      }
      this._graph = { nodes, indexedAt: Date.now(), fileCount: nodes.size };
      logStructured('info', 'repo-intel', `restored ${nodes.size} graph nodes from persistence`);
    } else {
      await this._fullIndex();
    }

    this._watchFileChanges();
    this._initialized = true;
    logStructured('info', 'repo-intel', `index active: ${this._graph.fileCount} files`);
  }

  getDb(): RepositoryIndexDb { return this._db; }

  getRankedFiles(intent: IntentManifest, activeFile?: string): FileNode[] {
    const nodes = Array.from(this._graph.nodes.values());

    // Instant symbol lookup: find files exporting matching symbols
    const matchingFiles = new Set<string>();
    for (const entity of intent.entities) {
      const dbMatches = this._db.findSymbols(entity);
      for (const match of dbMatches) {
        matchingFiles.add(match.filePath);
      }
    }

    const scored = nodes.map((node) => {
      let score = this._scoreFile(node, intent, activeFile);
      if (matchingFiles.has(node.path)) {
        score += 0.35; // major match boost
      }
      return {
        ...node,
        relevanceScore: Math.min(score, 1.0),
      };
    });

    scored.sort((a, b) => b.relevanceScore - a.relevanceScore);

    const threshold = 0.35;
    for (const node of scored) {
      if (node.relevanceScore >= threshold) {
        node.selectionReason = this._explainSelection(node, intent, activeFile, matchingFiles.has(node.path));
        node.selectionConfidence = Math.round(node.relevanceScore * 100);
      }
    }

    return scored;
  }

  getGraph(): RepoGraph { return this._graph; }
  getNode(path: string): FileNode | undefined { return this._graph.nodes.get(path); }
  getFileCount(): number { return this._graph.fileCount; }

  private async _fullIndex(): Promise<void> {
    if (this._indexing) { return; }
    this._indexing = true;
    try {
      const folders = vscode.workspace.workspaceFolders;
      if (!folders?.length) { return; }

      const uris = await vscode.workspace.findFiles(
        '**/*',
        `**/{${SKIP_DIRS.join(',')}}/**`,
        5000,
      );

      const nodes = new Map<string, FileNode>();
      const batchSize = 50;

      for (let i = 0; i < uris.length; i += batchSize) {
        const batch = uris.slice(i, i + batchSize);
        await Promise.all(batch.map(async (uri) => {
          const node = await this._indexFile(uri);
          if (node) { nodes.set(node.path, node); }
        }));
      }

      // Resolve importedBy edges
      for (const [path, node] of nodes) {
        for (const imp of node.imports) {
          const resolved = this._resolveImport(imp, path, nodes);
          if (resolved) {
            const target = nodes.get(resolved);
            if (target && !target.importedBy.includes(path)) {
              target.importedBy.push(path);
            }
          }
        }
      }

      this._graph = { nodes, indexedAt: Date.now(), fileCount: nodes.size };

      // Persist full index
      for (const node of nodes.values()) {
        this._db.setFile(node.path, {
          path: node.path,
          hash: String(node.lastModified), // simple file change hash
          mtime: node.lastModified,
          imports: node.imports,
          importedBy: node.importedBy,
          tokenEstimate: node.tokenEstimate,
        });
      }
      await this._db.save();
    } finally {
      this._indexing = false;
    }
  }

  private async _indexFile(uri: vscode.Uri): Promise<FileNode | null> {
    const path = vscode.workspace.asRelativePath(uri);
    const ext = '.' + path.split('.').pop();
    if (SKIP_EXTENSIONS.has(ext)) { return null; }
    if (SKIP_DIRS.some((d) => path.startsWith(d + '/'))) { return null; }

    try {
      const bytes = await vscode.workspace.fs.readFile(uri);
      const content = Buffer.from(bytes).toString('utf8');

      // Semantic Symbol Indexing
      const fileSymbols = symbolGraph.parseSymbols(path, content);
      this._db.setSymbols(path, fileSymbols);

      const imports = this._extractImports(content);
      const tokenEstimate = Math.ceil(content.length / 4);

      let lastModified = Date.now();
      try {
        const stat = await vscode.workspace.fs.stat(uri);
        lastModified = stat.mtime;
      } catch { /* ignore */ }

      return {
        path,
        imports,
        importedBy: [],
        symbols: fileSymbols.map(s => s.name),
        lastModified,
        tokenEstimate,
        relevanceScore: 0,
      };
    } catch {
      return null;
    }
  }

  private async _incrementalIndex(paths: string[]): Promise<void> {
    const folders = vscode.workspace.workspaceFolders;
    if (!folders?.length) { return; }

    for (const path of paths) {
      try {
        const uri = vscode.Uri.joinPath(folders[0].uri, path);
        const node = await this._indexFile(uri);
        if (node) {
          const old = this._graph.nodes.get(path);
          if (old) {
            for (const imp of old.imports) {
              const resolved = this._resolveImport(imp, path, this._graph.nodes);
              if (resolved) {
                const target = this._graph.nodes.get(resolved);
                if (target) {
                  target.importedBy = target.importedBy.filter((p) => p !== path);
                }
              }
            }
          }
          this._graph.nodes.set(path, node);

          this._db.setFile(path, {
            path,
            hash: String(node.lastModified),
            mtime: node.lastModified,
            imports: node.imports,
            importedBy: node.importedBy,
            tokenEstimate: node.tokenEstimate,
          });

          // Re-add importedBy edges
          for (const imp of node.imports) {
            const resolved = this._resolveImport(imp, path, this._graph.nodes);
            if (resolved) {
              const target = this._graph.nodes.get(resolved);
              if (target && !target.importedBy.includes(path)) {
                target.importedBy.push(path);
              }
            }
          }
        }
      } catch { /* ignore */ }
    }
    await this._db.save();
    logStructured('info', 'repo-intel', `incremental update: ${paths.length} files saved`);
  }

  private _watchFileChanges(): void {
    const watcher = vscode.workspace.createFileSystemWatcher('**/*');
    const markDirty = (uri: vscode.Uri) => {
      const path = vscode.workspace.asRelativePath(uri);
      if (SKIP_DIRS.some((d) => path.startsWith(d + '/'))) { return; }
      this._dirtyFiles.add(path);
      this._scheduleDirtyFlush();
    };

    watcher.onDidChange(markDirty);
    watcher.onDidCreate(markDirty);
    watcher.onDidDelete((uri) => {
      const path = vscode.workspace.asRelativePath(uri);
      this._graph.nodes.delete(path);
      this._db.removeFile(path);
      void this._db.save();
    });
    this._disposables.push(watcher);
  }

  private _scheduleDirtyFlush(): void {
    if (this._debounceTimer) { clearTimeout(this._debounceTimer); }
    this._debounceTimer = setTimeout(async () => {
      const batch = Array.from(this._dirtyFiles);
      this._dirtyFiles.clear();
      if (batch.length > 0) {
        await this._incrementalIndex(batch);
      }
    }, 800);
  }

  private _scoreFile(node: FileNode, intent: IntentManifest, activeFile?: string): number {
    let score = 0;
    if (activeFile) {
      const active = this._graph.nodes.get(activeFile);
      if (active) {
        if (active.imports.some((i) => node.path.includes(i.replace(/['"]/g, '')))) { score += 0.40; }
        if (node.importedBy.includes(activeFile)) { score += 0.35; }
        if (node.imports.includes(activeFile))    { score += 0.30; }
      }
      const activeDir = activeFile.substring(0, activeFile.lastIndexOf('/'));
      const nodeDir = node.path.substring(0, node.path.lastIndexOf('/'));
      if (activeDir && activeDir === nodeDir) { score += 0.10; }
    }

    for (const entity of intent.entities) {
      const entityLower = entity.toLowerCase();
      if (node.path.toLowerCase().includes(entityLower)) { score += 0.25; }
      if (node.symbols.some((s) => s.toLowerCase().includes(entityLower))) { score += 0.20; }
    }

    if (intent.domain) {
      const domainLower = intent.domain.toLowerCase();
      if (node.path.toLowerCase().includes(domainLower)) { score += 0.15; }
    }

    const ageHours = (Date.now() - node.lastModified) / 3_600_000;
    if (ageHours < 1)  { score += 0.12; }
    else if (ageHours < 24) { score += 0.06; }

    score += this._fileTypeRelevance(node.path, intent.type);
    return Math.min(score, 1.0);
  }

  private _fileTypeRelevance(path: string, intentType: string): number {
    const lower = path.toLowerCase();
    if (intentType === 'TESTING' && (lower.includes('test') || lower.includes('spec'))) { return 0.30; }
    if (intentType === 'DOCUMENTATION' && lower.endsWith('.md')) { return 0.25; }
    if (intentType === 'DEVOPS' && (lower.includes('dockerfile') || lower.includes('.yml') || lower.includes('terraform'))) { return 0.25; }
    return 0;
  }

  private _explainSelection(node: FileNode, intent: IntentManifest, activeFile?: string, isSymbolMatch?: boolean): string {
    if (isSymbolMatch) { return 'Semantic symbol lookup match'; }
    if (activeFile && node.importedBy.includes(activeFile)) { return `Imported by ${activeFile.split('/').pop()}`; }
    if (activeFile) {
      const active = this._graph.nodes.get(activeFile);
      if (active?.imports.some((i) => node.path.includes(i.replace(/['".\/]/g, '')))) {
        return `Directly imported by ${activeFile.split('/').pop()}`;
      }
    }
    for (const entity of intent.entities) {
      if (node.path.toLowerCase().includes(entity.toLowerCase())) { return `Matches entity "${entity}" in path`; }
    }
    if (intent.domain && node.path.toLowerCase().includes(intent.domain.toLowerCase())) {
      return `Part of the ${intent.domain} domain`;
    }
    return 'Relevant to task context';
  }

  private _extractImports(content: string): string[] {
    const imports = new Set<string>();
    const patterns = [
      /from\s+['"]([^'"]+)['"]/g,
      /require\s*\(\s*['"]([^'"]+)['"]\s*\)/g,
      /^(?:from\s+(\S+)\s+import|import\s+(\S+))/gm,
    ];
    for (const pattern of patterns) {
      const re = new RegExp(pattern.source, 'g');
      let m: RegExpExecArray | null;
      while ((m = re.exec(content)) !== null) {
        const imp = m[1] || m[2];
        if (imp && !imp.startsWith('http')) { imports.add(imp); }
      }
    }
    return Array.from(imports).slice(0, 50);
  }

  private _resolveImport(imp: string, fromPath: string, nodes: Map<string, FileNode>): string | null {
    if (!imp.startsWith('.')) { return null; }
    const dir = fromPath.substring(0, fromPath.lastIndexOf('/'));
    const candidates = [
      `${dir}/${imp}`,
      `${dir}/${imp}.ts`,
      `${dir}/${imp}.tsx`,
      `${dir}/${imp}.js`,
      `${dir}/${imp}.py`,
    ].map((p) => p.replace(/\/\//g, '/'));

    for (const candidate of candidates) {
      if (nodes.has(candidate)) { return candidate; }
    }
    return null;
  }

  dispose(): void {
    if (this._debounceTimer) { clearTimeout(this._debounceTimer); }
    vscode.Disposable.from(...this._disposables).dispose();
  }
}

export const repositoryIntelligence = new RepositoryIntelligence();

