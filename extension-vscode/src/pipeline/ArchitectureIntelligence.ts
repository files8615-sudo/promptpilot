/**
 * pipeline/ArchitectureIntelligence.ts
 * ──────────────────────────────────────
 * Architecture Pattern Intelligence
 *
 * Detects the architecture style of the project (DDD, MVC, Hexagonal, Clean,
 * Event-Driven, CQRS) by scanning directory structures and file patterns.
 * Injects a constraint block into every compiled prompt that tells the AI
 * "Maintain this architecture" — preventing it from introducing anti-patterns.
 */
import * as vscode from 'vscode';
import { logStructured } from '../utils/logger';

export type ArchStyle =
  | 'DDD'
  | 'MVC'
  | 'HEXAGONAL'
  | 'CLEAN'
  | 'EVENT_DRIVEN'
  | 'CQRS'
  | 'LAYERED'
  | 'UNKNOWN';

export interface ArchitectureProfile {
  style: ArchStyle;
  confidence: number;     // 0–100
  layers: string[];       // detected layer directories
  conventions: string[];  // e.g. ["use Repository pattern", "commands go in /commands"]
  promptConstraint: string;
}

const STYLE_SIGNALS: Array<{ style: ArchStyle; dirs: string[]; files: string[] }> = [
  {
    style: 'DDD',
    dirs: ['domain', 'application', 'infrastructure', 'bounded-contexts', 'aggregates', 'value-objects'],
    files: ['aggregate.ts', 'entity.ts', 'domain-event.ts', 'repository.ts'],
  },
  {
    style: 'HEXAGONAL',
    dirs: ['ports', 'adapters', 'primary', 'secondary', 'driven', 'driving'],
    files: ['port.ts', 'adapter.ts', 'inbound.ts', 'outbound.ts'],
  },
  {
    style: 'CLEAN',
    dirs: ['usecases', 'use_cases', 'entities', 'interface_adapters', 'frameworks'],
    files: ['usecase.ts', 'interactor.ts', 'presenter.ts', 'gateway.ts'],
  },
  {
    style: 'CQRS',
    dirs: ['commands', 'queries', 'events', 'handlers', 'projections', 'read-models'],
    files: ['command.ts', 'query.ts', 'event-handler.ts', 'projection.ts'],
  },
  {
    style: 'EVENT_DRIVEN',
    dirs: ['events', 'consumers', 'producers', 'subscribers', 'publishers', 'listeners'],
    files: ['event.ts', 'consumer.ts', 'publisher.ts', 'listener.ts'],
  },
  {
    style: 'MVC',
    dirs: ['controllers', 'models', 'views', 'routes', 'middleware'],
    files: ['controller.ts', 'model.ts', 'router.ts'],
  },
];

const STYLE_CONSTRAINTS: Record<ArchStyle, string> = {
  DDD: 'Follow DDD: all business logic lives in the Domain layer. No framework imports in Domain. Use Aggregates, Value Objects, and Domain Events.',
  HEXAGONAL: 'Follow Hexagonal Architecture: all dependencies point inward. New features must define a Port and provide an Adapter. Never import infrastructure in domain.',
  CLEAN: 'Follow Clean Architecture: depend only inward (Entities → Use Cases → Interface Adapters → Frameworks). Use Cases must not reference HTTP or DB directly.',
  CQRS: 'Follow CQRS: separate Command handlers from Query handlers. Write models must not be reused for reads. Emit Domain Events on every state change.',
  EVENT_DRIVEN: 'Follow Event-Driven design: services communicate only via events. No direct service-to-service calls. Consumers must be idempotent.',
  MVC: 'Follow MVC: Controllers only parse request/response. Business logic in Services or Models. No raw SQL in Controllers.',
  LAYERED: 'Follow Layered Architecture: Presentation → Business → Data. No upward dependencies.',
  UNKNOWN: '',
};

export class ArchitectureIntelligence {
  private _profile: ArchitectureProfile | null = null;

  async analyze(): Promise<ArchitectureProfile> {
    if (this._profile) { return this._profile; }

    const folders = vscode.workspace.workspaceFolders;
    if (!folders?.length) { return this._unknown(); }
    const root = folders[0].uri;

    // Read workspace directory structure (2 levels deep)
    const topDirs = new Set<string>();
    try {
      const entries = await vscode.workspace.fs.readDirectory(root);
      for (const [name, type] of entries) {
        if (type === vscode.FileType.Directory) { topDirs.add(name.toLowerCase()); }
      }
      // check src/* subdirectories too
      for (const srcDir of ['src', 'lib', 'app']) {
        try {
          const srcEntries = await vscode.workspace.fs.readDirectory(
            vscode.Uri.joinPath(root, srcDir)
          );
          for (const [name, type] of srcEntries) {
            if (type === vscode.FileType.Directory) { topDirs.add(name.toLowerCase()); }
          }
        } catch { /* skip */ }
      }
    } catch { /* ignore */ }

    let bestStyle: ArchStyle = 'UNKNOWN';
    let bestScore = 0;
    const detectedLayers: string[] = [];

    for (const sig of STYLE_SIGNALS) {
      let score = 0;
      const matchedDirs: string[] = [];
      for (const dir of sig.dirs) {
        if (topDirs.has(dir)) { score += 15; matchedDirs.push(dir); }
      }
      if (score > bestScore) {
        bestScore = score;
        bestStyle = sig.style;
        detectedLayers.splice(0, detectedLayers.length, ...matchedDirs);
      }
    }

    const confidence = Math.min(bestScore, 100);
    const conventions = this._buildConventions(bestStyle, detectedLayers);

    this._profile = {
      style: bestStyle,
      confidence,
      layers: detectedLayers,
      conventions,
      promptConstraint: STYLE_CONSTRAINTS[bestStyle],
    };

    logStructured('info', 'architecture-intelligence', `detected architecture: ${bestStyle} (${confidence}% confidence)`);
    return this._profile;
  }

  invalidate(): void { this._profile = null; }

  private _buildConventions(_style: ArchStyle, layers: string[]): string[] {
    const convs: string[] = [];
    if (layers.includes('domain'))      { convs.push('Business logic belongs in /domain'); }
    if (layers.includes('commands'))    { convs.push('Write operations must go through /commands handlers'); }
    if (layers.includes('controllers')) { convs.push('Controllers must delegate to Services — no logic in controllers'); }
    if (layers.includes('adapters'))    { convs.push('Infrastructure implementations go in /adapters'); }
    return convs;
  }

  private _unknown(): ArchitectureProfile {
    return { style: 'UNKNOWN', confidence: 0, layers: [], conventions: [], promptConstraint: '' };
  }
}

export const architectureIntelligence = new ArchitectureIntelligence();
