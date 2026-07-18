/**
 * pipeline/WorkspaceIntelligence.ts
 * ──────────────────────────────────
 * Workspace Topology Intelligence
 *
 * Performs a one-time structural scan of the workspace to classify the project
 * into layers: monorepo, microservices, frontend, backend, libraries, packages,
 * docs, and tests. Every subsequent engine uses this topology to rank files
 * correctly and avoid irrelevant cross-layer context pollution.
 */
import * as vscode from 'vscode';
import { logStructured } from '../utils/logger';

export type WorkspaceLayer =
  | 'MONOREPO'
  | 'MICROSERVICES'
  | 'FRONTEND'
  | 'BACKEND'
  | 'LIBRARY'
  | 'PACKAGES'
  | 'DOCS'
  | 'TESTS'
  | 'UNKNOWN';

export interface WorkspaceTopology {
  layers: WorkspaceLayer[];
  rootPackageCount: number;
  hasWorkspaces: boolean;
  testDirs: string[];
  docDirs: string[];
  sourceDirs: string[];
  detectedAt: number;
}

const MONOREPO_MARKERS  = ['lerna.json', 'pnpm-workspace.yaml', 'nx.json', 'rush.json'];
const MICROSERVICE_DIRS = ['services', 'apps', 'microservices'];
const FRONTEND_MARKERS  = ['vite.config', 'next.config', 'nuxt.config', 'angular.json', 'svelte.config'];
const BACKEND_MARKERS   = ['main.py', 'app.py', 'server.ts', 'server.js', 'manage.py', 'Cargo.toml'];
const TEST_DIR_NAMES    = ['tests', '__tests__', 'test', 'spec', 'e2e'];
const DOC_DIR_NAMES     = ['docs', 'documentation', 'wiki', 'pages'];

export class WorkspaceIntelligence {
  private _topology: WorkspaceTopology | null = null;

  async analyze(): Promise<WorkspaceTopology> {
    if (this._topology) { return this._topology; }

    const folders = vscode.workspace.workspaceFolders;
    if (!folders?.length) {
      return this._empty();
    }

    const root = folders[0].uri;
    const layers = new Set<WorkspaceLayer>();
    const testDirs:   string[] = [];
    const docDirs:    string[] = [];
    const sourceDirs: string[] = [];

    // Scan for monorepo markers
    for (const marker of MONOREPO_MARKERS) {
      try {
        await vscode.workspace.fs.stat(vscode.Uri.joinPath(root, marker));
        layers.add('MONOREPO');
        break;
      } catch { /* not present */ }
    }

    // Check package.json workspaces
    let hasWorkspaces = false;
    let rootPackageCount = 0;
    try {
      const pkgUri  = vscode.Uri.joinPath(root, 'package.json');
      const pkgData = Buffer.from(await vscode.workspace.fs.readFile(pkgUri)).toString('utf8');
      const pkg     = JSON.parse(pkgData) as { workspaces?: unknown };
      if (pkg.workspaces) { hasWorkspaces = true; layers.add('PACKAGES'); }
    } catch { /* no package.json */ }

    // Scan direct child directories
    try {
      const entries = await vscode.workspace.fs.readDirectory(root);
      for (const [name, type] of entries) {
        if (type !== vscode.FileType.Directory) { continue; }
        const lower = name.toLowerCase();

        if (MICROSERVICE_DIRS.includes(lower)) { layers.add('MICROSERVICES'); }
        if (TEST_DIR_NAMES.includes(lower))    { layers.add('TESTS');  testDirs.push(name); }
        if (DOC_DIR_NAMES.includes(lower))     { layers.add('DOCS');   docDirs.push(name); }
        if (['src', 'lib', 'core', 'shared'].includes(lower)) { sourceDirs.push(name); }
        if (lower === 'packages' || lower === 'libs') { layers.add('LIBRARY'); rootPackageCount++; }
      }
    } catch { /* ignore */ }

    // Scan for frontend/backend markers
    for (const marker of FRONTEND_MARKERS) {
      const found = await vscode.workspace.findFiles(`${marker}*`, undefined, 1);
      if (found.length > 0) { layers.add('FRONTEND'); break; }
    }
    for (const marker of BACKEND_MARKERS) {
      const found = await vscode.workspace.findFiles(`**/${marker}`, undefined, 1);
      if (found.length > 0) { layers.add('BACKEND'); break; }
    }

    if (layers.size === 0) { layers.add('UNKNOWN'); }

    this._topology = {
      layers: Array.from(layers),
      rootPackageCount,
      hasWorkspaces,
      testDirs,
      docDirs,
      sourceDirs,
      detectedAt: Date.now(),
    };

    logStructured('info', 'workspace-intelligence', 'topology scan complete', {
      layers: this._topology.layers.join(', '),
    });

    return this._topology;
  }

  /** Invalidate cached topology (e.g. after workspace folder change) */
  invalidate(): void { this._topology = null; }

  private _empty(): WorkspaceTopology {
    return { layers: ['UNKNOWN'], rootPackageCount: 0, hasWorkspaces: false, testDirs: [], docDirs: [], sourceDirs: [], detectedAt: Date.now() };
  }
}

export const workspaceIntelligence = new WorkspaceIntelligence();
