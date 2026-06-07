import * as vscode from 'vscode';

export class AnalysisCodeLensProvider implements vscode.CodeLensProvider {
  onDidChangeCodeLenses?: vscode.Event<void> | undefined;

  provideCodeLenses(
    document: vscode.TextDocument,
    token: vscode.CancellationToken
  ): vscode.CodeLens[] {
    void token;
    const codeLenses: vscode.CodeLens[] = [];

    // Add a code lens at the top of the file if there's any content
    if (document.getText().length > 0) {
      const firstLine = document.lineAt(0);
      const codeLens = new vscode.CodeLens(firstLine.range);
      codeLenses.push(codeLens);
    }

    return codeLenses;
  }

  resolveCodeLens(
    codeLens: vscode.CodeLens,
    token: vscode.CancellationToken
  ): vscode.CodeLens {
    void token;
    codeLens.command = {
      title: '🚀 Optimize this prompt',
      command: 'universal-ai.optimizeSelection',
      arguments: [],
    };
    return codeLens;
  }
}
