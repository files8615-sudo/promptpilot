/**
 * utils/config.ts
 * ─────────────────
 * Typed accessor for VS Code workspace configuration.
 * All configuration reads go through this module — no raw
 * `vscode.workspace.getConfiguration` calls scattered in business logic.
 */
import * as vscode from 'vscode';
import type { PricingModelKey } from '../store';
import { PRICING_MODELS } from '../store';

const NS = 'universal-ai';

export interface ExtensionConfig {
  apiBaseUrl: string;
  enableSemanticCache: boolean;
  enableFilePicker: boolean;
  pricingModel: PricingModelKey;
}

export function readConfig(): ExtensionConfig {
  const cfg = vscode.workspace.getConfiguration(NS);

  const rawModel   = cfg.get<string>('pricingModel', 'gpt-4o');
  const pricingModel = (rawModel in PRICING_MODELS ? rawModel : 'gpt-4o') as PricingModelKey;

  return {
    apiBaseUrl:          cfg.get<string>('apiBaseUrl', 'http://127.0.0.1:8000').trim(),
    enableSemanticCache: cfg.get<boolean>('enableSemanticCache', true),
    enableFilePicker:    cfg.get<boolean>('enableFilePicker', true),
    pricingModel,
  };
}

export function onConfigChange(
  cb: (config: ExtensionConfig) => void,
): vscode.Disposable {
  return vscode.workspace.onDidChangeConfiguration((e) => {
    if (e.affectsConfiguration(NS)) {
      cb(readConfig());
    }
  });
}
