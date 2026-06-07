import * as vscode from 'vscode';
import * as crypto from 'crypto';


/**
 * Interface representing a cryptographically signed command request.
 */
export interface SignedIPCMessage {
  action: string;
  payload: any;
  signature: string;
  nonce: string;
  timestamp: number;
}

/**
 * Zero-Trust Webview IPC Sandbox & Communication Bridge.
 * Enforces cryptographic signed attestations, volatile token lifecycles, and
 * interactive double-prompt human-in-the-loop permission gates.
 */
export class SandboxIPCBridge {
  private readonly secretKey: Buffer;
  private readonly volatileToken: string;
  private readonly usedNonces: Set<string> = new Set();
  private readonly maxSkewSeconds: number = 30; // Max allowed clock skew

  constructor() {
    // Generate a secure volatile signing key and session token for the extension host lifecycle.
    // This lives purely in volatile memory (never written to localStorage or disk)
    this.secretKey = crypto.randomBytes(32);
    this.volatileToken = crypto.randomBytes(32).toString('hex');
  }

  /**
   * Returns the volatile token for authorization headers.
   */
  public getVolatileToken(): string {
    return this.volatileToken;
  }

  /**
   * Generates a signed IPC message payload that the webview can present
   * back to the host for executing a trusted operation.
   */
  public createSignedMessage(action: string, payload: any): SignedIPCMessage {
    const nonce = crypto.randomBytes(16).toString('hex');
    const timestamp = Date.now();
    const dataToSign = JSON.stringify({ action, payload, nonce, timestamp });
    
    const signature = crypto
      .createHmac('sha256', this.secretKey)
      .update(dataToSign)
      .digest('hex');

    return {
      action,
      payload,
      signature,
      nonce,
      timestamp
    };
  }

  /**
   * Validates a cryptographically signed message from the webview.
   * Guarantees integrity, prevents replay attacks (nonce check), and enforces fresh timestamps.
   */
  public validateMessage(message: SignedIPCMessage): boolean {
    const { action, payload, signature, nonce, timestamp } = message;

    // 1. Replay Attack Prevention (Nonce Check)
    if (this.usedNonces.has(nonce)) {
      console.error(`SandboxIPC: Replay attack detected. Nonce ${nonce} already used.`);
      return false;
    }

    // 2. Freshness Check (Skew limits)
    const age = Math.abs(Date.now() - timestamp) / 1000;
    if (age > this.maxSkewSeconds) {
      console.error(`SandboxIPC: Clock skew exceeded. Age: ${age}s (limit: ${this.maxSkewSeconds}s)`);
      return false;
    }

    // 3. Signature Verification
    const dataToSign = JSON.stringify({ action, payload, nonce, timestamp });
    const expectedSignature = crypto
      .createHmac('sha256', this.secretKey)
      .update(dataToSign)
      .digest('hex');

    if (!crypto.timingSafeEqual(Buffer.from(signature, 'hex'), Buffer.from(expectedSignature, 'hex'))) {
      console.error(`SandboxIPC: Invalid cryptographic signature for action: ${action}`);
      return false;
    }

    // Commit nonce to prevent future replay
    this.usedNonces.add(nonce);
    return true;
  }

  /**
   * DOM Sanitizer helper to prevent Webview XSS (cross-site scripting).
   * Strips script tags, unsafe inline event handlers, and javascript: protocols.
   */
  public sanitizeHTML(html: string): string {
    return html
      .replace(/<script\b[^<]*(?:(?!<\/script>)<[^<]*)*<\/script>/gi, '[REMOVED SCRIPT]')
      .replace(/on\w+\s*=\s*["'][^"']*["']/gi, '') // inline JS handlers
      .replace(/javascript:\s*[^"']*/gi, '[REMOVED PROTOCOL]');
  }

  /**
   * Human-in-the-Loop Double-Prompt Permission Gate.
   * Prompts the user twice with explicit warnings before executing high-risk operations
   * (e.g. executing a terminal command, modifying workspace configurations, or bulk file editing).
   */
  public async doublePromptAuthorization(
    operationName: string, 
    riskDetails: string
  ): Promise<boolean> {
    // Prompt 1: Initial Warning
    const response1 = await vscode.window.showWarningMessage(
      `⚠️ [SECURITY ATTENTION] The AI is requesting authorization to perform a high-risk operation:\n\n${operationName}\n\nDetails: ${riskDetails}\n\nDo you want to proceed?`,
      { modal: true },
      'Continue Authorization',
      'Deny Request'
    );

    if (response1 !== 'Continue Authorization') {
      return false;
    }

    // Prompt 2: Explicit Second Confirmation to bypass social engineering / blind approvals
    const response2 = await vscode.window.showWarningMessage(
      `⛔ [CRITICAL CONFIRMATION] Are you absolutely certain you trust this operation?\n\nThis execution could alter your system state, execute local commands, or expose workspace data.\n\nType of Action: ${operationName}`,
      { modal: true },
      'Confirm & Execute',
      'Cancel Operation'
    );

    return response2 === 'Confirm & Execute';
  }

  /**
   * Handles incoming IPC messages from Webview safely under the Zero-Trust Sandbox.
   */
  public async handleIPCMessage(
    message: SignedIPCMessage, 
    onExecute: (action: string, payload: any) => Promise<any>
  ): Promise<{ success: boolean; data?: any; error?: string }> {
    // 1. Verify cryptographic validity
    if (!this.validateMessage(message)) {
      return { success: false, error: 'Cryptographic validation failed' };
    }

    const { action, payload } = message;

    // 2. High-Risk Action Identification & Human-in-the-loop check
    const isHighRisk = ['executeTerminal', 'modifyWorkspace', 'bulkFileEdit', 'runSystemCommand'].includes(action);
    
    if (isHighRisk) {
      const riskDetails = payload?.details || JSON.stringify(payload);
      const authorized = await this.doublePromptAuthorization(action, riskDetails);
      if (!authorized) {
        logger_warn(`User denied high-risk execution request for action: ${action}`);
        return { success: false, error: 'User denied authorization for high-risk operation' };
      }
    }

    // 3. Execution
    try {
      const data = await onExecute(action, payload);
      return { success: true, data };
    } catch (e: any) {
      console.error(`SandboxIPC: Execution error for ${action}:`, e);
      return { success: false, error: e.message || 'Execution error' };
    }
  }
}

function logger_warn(msg: string) {
  console.warn(`[SandboxIPCBridge:Warning] ${msg}`);
}

// Module-level singleton
export const sandboxIPCBridge = new SandboxIPCBridge();
