import { randomBytes } from "crypto";
import * as path from "path";
import * as vscode from "vscode";
import { readCommit, runIndex, runWhy } from "./client";
import type { DecisionCard } from "./types";
import { renderWhyHtml } from "./webview";

function cliPath(): string {
  return vscode.workspace.getConfiguration("codegraph").get<string>("cliPath") || "codegraph";
}

async function indexWorkspace(root: string): Promise<void> {
  await vscode.window.withProgress(
    { location: vscode.ProgressLocation.Notification, title: "CodeGraph: indexing workspace" },
    async () => {
      const result = await runIndex(cliPath(), root);
      void vscode.window.showInformationMessage(
        `CodeGraph: indexed ${result.nodes} node versions, ${result.decisions} records`
      );
    }
  );
}

async function openSource(root: string, decision: DecisionCard): Promise<void> {
  const commit = /^commit ([a-f0-9]{7,64})$/i.exec(decision.source_ref);
  if (commit) {
    const content = await readCommit(root, commit[1]);
    await vscode.window.showTextDocument(
      await vscode.workspace.openTextDocument({ content, language: "diff" }), { preview: true }
    );
    return;
  }
  if (!decision.file_path) return;
  const target = path.resolve(root, decision.file_path);
  const relative = path.relative(root, target);
  if (relative === ".." || relative.startsWith(".." + path.sep) || path.isAbsolute(relative)) return;
  const document = await vscode.workspace.openTextDocument(vscode.Uri.file(target));
  const editor = await vscode.window.showTextDocument(document, { preview: true });
  if (decision.line && decision.line <= document.lineCount) {
    const position = new vscode.Position(decision.line - 1, 0);
    editor.revealRange(new vscode.Range(position, position), vscode.TextEditorRevealType.InCenter);
  }
}

function report(error: unknown): void {
  void vscode.window.showErrorMessage(
    `CodeGraph: ${error instanceof Error ? error.message : String(error)}`
  );
}

export function activate(context: vscode.ExtensionContext): void {
  context.subscriptions.push(
    vscode.commands.registerCommand("codegraph.showDecision", async () => {
      const editor = vscode.window.activeTextEditor;
      if (!editor || editor.document.uri.scheme !== "file") {
        void vscode.window.showWarningMessage("CodeGraph: open a local file first");
        return;
      }
      const doc = editor.document;
      if (doc.isDirty) {
        void vscode.window.showWarningMessage("CodeGraph: save the file before querying this line.");
        return;
      }
      const line = editor.selection.active.line + 1;
      const folder = vscode.workspace.getWorkspaceFolder(doc.uri);
      const root = folder?.uri.fsPath || path.dirname(doc.uri.fsPath);
      const snippet = doc.getText(
        new vscode.Range(Math.max(0, line - 3), 0, Math.min(doc.lineCount, line + 2), 0)
      );
      try {
        const result = await runWhy(cliPath(), doc.uri.fsPath, line, folder?.uri.fsPath);
        const panel = vscode.window.createWebviewPanel(
          "codegraphDecision", "CodeGraph: Decision", vscode.ViewColumn.Beside,
          { enableScripts: true }
        );
        const nonce = randomBytes(16).toString("hex");
        panel.webview.html = renderWhyHtml(result, snippet, nonce);
        const cards = result.decisions.length ? result.decisions : result.related || [];
        const listener = panel.webview.onDidReceiveMessage(async (msg) => {
          try {
            if (msg?.type === "source" && Number.isInteger(msg.index) && cards[msg.index]) {
              await openSource(result.root || root, cards[msg.index]);
            } else if (msg?.type === "index" && result.error) {
              await indexWorkspace(result.root || root);
              const refreshed = await runWhy(cliPath(), doc.uri.fsPath, line, folder?.uri.fsPath);
              cards.splice(0, cards.length, ...(refreshed.decisions.length
                ? refreshed.decisions : refreshed.related || []));
              panel.webview.html = renderWhyHtml(refreshed, snippet, nonce);
            }
          } catch (error) {
            report(error);
          }
        });
        panel.onDidDispose(() => listener.dispose());
      } catch (error) {
        report(error);
      }
    }),
    vscode.commands.registerCommand("codegraph.indexWorkspace", async () => {
      const folders = vscode.workspace.workspaceFolders || [];
      const doc = vscode.window.activeTextEditor?.document;
      const folder = doc && vscode.workspace.getWorkspaceFolder(doc.uri);
      const target = folder || (folders.length > 1
        ? await vscode.window.showWorkspaceFolderPick() : folders[0]);
      if (target) await indexWorkspace(target.uri.fsPath).catch(report);
      else if (!folders.length) void vscode.window.showWarningMessage("CodeGraph: open a workspace folder");
    }),
    vscode.commands.registerCommand("codegraph.openWebView", () => {
      void vscode.env.openExternal(vscode.Uri.parse("http://127.0.0.1:8080/"));
    })
  );

  if (vscode.workspace.getConfiguration("codegraph").get<boolean>("autoIndex")) {
    void vscode.commands.executeCommand("codegraph.indexWorkspace");
  }
}
