/**
 * pipeline/ContextReplay.ts
 * ──────────────────────────
 * Context Replay & Configuration Record Engine
 *
 * Saves, restores, and replays exact context configurations (files, states,
 * queries, and compression levels) to replicate prompt environments.
 */
import * as vscode from 'vscode';
import * as fs from 'fs';
import * as path from 'path';
import { logStructured } from '../utils/logger';
import type { ContextPlan } from './ContextEngine';

export interface ReplayRecord {
  id: string;
  name: string;
  timestamp: number;
  query: string;
  pricingModel: string;
  files: Array<{
    path: string;
    status: string;
    compressionLevel: number;
  }>;
}

export class ContextReplay {
  private _replayPath: string | null = null;

  constructor(context?: vscode.ExtensionContext) {
    if (context) {
      const dir = context.storageUri?.fsPath || context.globalStorageUri.fsPath;
      if (!fs.existsSync(dir)) {
        try {
          fs.mkdirSync(dir, { recursive: true });
        } catch { /* ignore */ }
      }
      this._replayPath = path.join(dir, 'promptpilot_context_replays.json');
    }
  }

  /** Record current context plan for later replay */
  async record(name: string, query: string, pricingModel: string, plan: ContextPlan): Promise<string> {
    const id = `replay-${Date.now()}`;
    const record: ReplayRecord = {
      id,
      name,
      timestamp: Date.now(),
      query,
      pricingModel,
      files: plan.files.map((f) => ({
        path: f.node.path,
        status: f.status,
        compressionLevel: f.allocatedTokens >= f.node.tokenEstimate ? 0 : 1, // mapping approximation
      })),
    };

    try {
      const list = await this.list();
      list.push(record);
      if (this._replayPath) {
        await fs.promises.writeFile(this._replayPath, JSON.stringify(list, null, 2), 'utf8');
      }
      logStructured('info', 'replay', `recorded context config "${name}" with ID ${id}`);
    } catch (err) {
      logStructured('error', 'replay', 'failed to record replay config', { err: String(err) });
    }

    return id;
  }

  /** List all recorded replays */
  async list(): Promise<ReplayRecord[]> {
    if (!this._replayPath || !fs.existsSync(this._replayPath)) {
      return [];
    }
    try {
      const raw = await fs.promises.readFile(this._replayPath, 'utf8');
      return JSON.parse(raw) as ReplayRecord[];
    } catch {
      return [];
    }
  }

  /** Delete a replay by ID */
  async delete(id: string): Promise<void> {
    if (!this._replayPath || !fs.existsSync(this._replayPath)) { return; }
    try {
      const list = await this.list();
      const updated = list.filter((r) => r.id !== id);
      await fs.promises.writeFile(this._replayPath, JSON.stringify(updated, null, 2), 'utf8');
    } catch (err) {
      logStructured('error', 'replay', `failed to delete replay config ${id}`, { err: String(err) });
    }
  }
}

/** Singleton */
export const contextReplay = new ContextReplay();
