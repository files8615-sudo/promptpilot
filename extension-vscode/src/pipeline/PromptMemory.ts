/**
 * pipeline/PromptMemory.ts
 * ─────────────────────────
 * Developer Prompt Optimization Memory Store
 *
 * Saves prompt histories and outcomes, mapping past queries to successful
 * parameters to align optimization with user patterns.
 */
import * as vscode from 'vscode';
import * as fs from 'fs';
import * as path from 'path';
import { logStructured } from '../utils/logger';

export interface PromptMemoryRecord {
  id: string;
  timestamp: number;
  rawPrompt: string;
  selectedModel: string;
  tokensSaved: number;
  rating: number; // 1-5 user feedback score
}

export class PromptMemory {
  private _memoryPath: string | null = null;

  constructor(context?: vscode.ExtensionContext) {
    if (context) {
      const dir = context.storageUri?.fsPath || context.globalStorageUri.fsPath;
      if (!fs.existsSync(dir)) {
        try {
          fs.mkdirSync(dir, { recursive: true });
        } catch { /* ignore */ }
      }
      this._memoryPath = path.join(dir, 'promptpilot_memory.json');
    }
  }

  /** Record prompt result */
  async save(rawPrompt: string, selectedModel: string, tokensSaved: number, rating = 5): Promise<void> {
    const record: PromptMemoryRecord = {
      id: `mem-${Date.now()}`,
      timestamp: Date.now(),
      rawPrompt,
      selectedModel,
      tokensSaved,
      rating,
    };

    try {
      const list = await this.list();
      list.push(record);
      if (this._memoryPath) {
        await fs.promises.writeFile(this._memoryPath, JSON.stringify(list, null, 2), 'utf8');
      }
    } catch (err) {
      logStructured('error', 'memory', 'failed to save prompt memory', { err: String(err) });
    }
  }

  /** List all prompt memory records */
  async list(): Promise<PromptMemoryRecord[]> {
    if (!this._memoryPath || !fs.existsSync(this._memoryPath)) {
      return [];
    }
    try {
      const raw = await fs.promises.readFile(this._memoryPath, 'utf8');
      return JSON.parse(raw) as PromptMemoryRecord[];
    } catch {
      return [];
    }
  }
}

/** Singleton */
export const promptMemory = new PromptMemory();
