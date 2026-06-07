import * as vscode from 'vscode';
import { apiService } from '../api';
import { raceWithAbort, stringifyError } from '../reliability';

export class UniversalAIChatParticipant implements vscode.Disposable {
  private chatParticipant: vscode.ChatParticipant;

  constructor(context: vscode.ExtensionContext) {
    this.chatParticipant = vscode.chat.createChatParticipant(
      'universal-ai',
      (request, context, stream, token) => this.handleChat(request, context, stream, token)
    );

    this.chatParticipant.iconPath = new vscode.ThemeIcon('lightbulb');
    this.chatParticipant.followupProvider = {
      provideFollowups: (_result, _context, _token) => {
        return [
          {
            prompt: 'Explain the optimization',
            label: 'Explain',
            tooltip: 'Show how tokens were optimized',
          },
          {
            prompt: 'Show token breakdown',
            label: 'Token Breakdown',
            tooltip: 'Display token usage details',
          },
          {
            prompt: 'Analyze for advanced mode',
            label: 'Advanced Analysis',
            tooltip: 'Run advanced complexity analysis',
          },
        ];
      },
    };

    context.subscriptions.push(this.chatParticipant);
  }

  private async handleChat(
    request: vscode.ChatRequest,
    context: vscode.ChatContext,
    stream: vscode.ChatResponseStream,
    token: vscode.CancellationToken
  ): Promise<vscode.ChatResult> {
    void context;
    const abortController = new AbortController();
    const cancellationSubscription = token.onCancellationRequested(() => {
      abortController.abort();
    });

    try {
      stream.progress('🔍 Analyzing your query with workspace context...');

      // Get workspace files for context (gated by workspace trust)
      let workspaceFiles: string[] = [];
      const isTrusted = typeof vscode.workspace.isTrusted === 'boolean' ? vscode.workspace.isTrusted : true;
      
      if (isTrusted && vscode.workspace.workspaceFolders) {
        const files = await raceWithAbort(
          Promise.resolve(vscode.workspace.findFiles('**/*', '**/node_modules/**', 50)),
          abortController.signal,
        );
        workspaceFiles = files.map((f) => vscode.workspace.asRelativePath(f));
      } else if (!isTrusted) {
        stream.progress('⚠️ Workspace context not available in untrusted workspaces. Analyzing prompt only.');
      }

      if (abortController.signal.aborted || token.isCancellationRequested) {
        stream.progress('Request cancelled.');
        return { metadata: { command: 'cancelled' } };
      }

      // Check semantic cache first
      const cacheCheck = await apiService.checkEmbeddingsCache({
        query: request.prompt,
        workspace_files: workspaceFiles,
      }, abortController.signal);

      if (cacheCheck.cached && cacheCheck.result) {
        stream.progress('✓ Found cached response (semantic cache hit)');
        stream.markdown(`
**Optimization Result** (cached):

\`\`\`
${cacheCheck.result.optimized_prompt}
\`\`\`

**Metrics:**
- Tokens Saved: **${cacheCheck.result.tokens_saved}**
- Precision: **${(cacheCheck.result.precision_metric * 100).toFixed(1)}%**
- Complexity: **${cacheCheck.result.complexity}**
- Model: **${cacheCheck.result.selected_model}**
        `);
      } else {
        stream.progress('📊 Analyzing complexity level...');

        const response = await apiService.analyzePrompt({
          prompt: request.prompt,
          workspace_files: workspaceFiles,
          bypass_cache: false,
        }, undefined, abortController.signal);

        stream.progress('✓ Complexity analysis complete');
        stream.progress(`🤖 Selected Agent: ${response.selected_model}`);
        stream.progress('🧠 Extracting high-signal knowledge...');

        stream.markdown(`
**Optimization Result:**

\`\`\`
${response.optimized_prompt}
\`\`\`

**Analysis Details:**
- **Tokens Saved:** ${response.tokens_saved}
- **Precision Metric:** ${(response.precision_metric * 100).toFixed(1)}%
- **Complexity Level:** ${response.complexity.toUpperCase()}
- **Selected Model:** ${response.selected_model}

**Analysis Stages:**
- Complexity Analysis: ${response.analysis_stages?.complexity_analysis || 'Complete'}
- Agent Routing: ${response.analysis_stages?.agent_routing || 'Complete'}
- Signal Extraction: ${response.analysis_stages?.signal_extraction || 'Complete'}

${response.pruned_context && response.pruned_context.length > 0
  ? `
**Removed Tokens** (for transparency):
${response.pruned_context.map((token: string) => `- ${token}`).join('\n')}
`
  : ''}
        `);
      }

      return { metadata: { command: 'universal-ai-analyze' } };
    } catch (error) {
      if (token.isCancellationRequested) {
        stream.progress('Request cancelled.');
        return { metadata: { command: 'cancelled' } };
      }

      const errorMsg = error instanceof Error ? error.message : stringifyError(error);
      stream.markdown(`❌ **Error:** ${errorMsg}`);
      return { metadata: { command: 'error' } };
    } finally {
      cancellationSubscription.dispose();
    }
  }

  dispose(): void {
    this.chatParticipant.dispose();
  }
}
