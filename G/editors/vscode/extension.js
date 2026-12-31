"use strict";

const fs = require("fs");
const path = require("path");
const vscode = require("vscode");
const { LanguageClient, TransportKind } = require("vscode-languageclient/node");

let client = null;

/**
 * Tìm đường dẫn tuyệt đối tới điểm vào Language Server `tools/glsp/__main__.py`
 * (hỗ trợ fallback về `tools/glsp.py` cho bản cũ).
 * Ưu tiên: cấu hình `glsp.serverPath` -> thư mục workspace -> vị trí tương đối từ extension.
 */
function resolveServerPath(config) {
  const workspaceFolders = vscode.workspace.workspaceFolders || [];
  const firstWs = workspaceFolders.length > 0 ? workspaceFolders[0].uri.fsPath : "";

  const configured = (config.get("serverPath") || "").trim();
  if (configured) {
    const expanded = firstWs
      ? configured.replace(/\$\{workspaceFolder\}/g, firstWs)
      : configured;
    return path.resolve(expanded);
  }

  for (const folder of workspaceFolders) {
    const wsRoot = folder.uri.fsPath;
    const candidates = [
      path.join(wsRoot, "tools", "glsp", "__main__.py"),
      path.join(wsRoot, "G", "tools", "glsp", "__main__.py"),
      path.join(wsRoot, "tools", "glsp.py"),
      path.join(wsRoot, "G", "tools", "glsp.py"),
    ];
    for (const c of candidates) {
      if (fs.existsSync(c)) {
        return c;
      }
    }
  }

  return path.resolve(__dirname, "..", "..", "tools", "glsp", "__main__.py");
}

function buildServerArgs(serverPath, config) {
  const args = [serverPath];
  if (config.get("freestanding")) {
    args.push("--freestanding");
  }
  const target = (config.get("target") || "").trim();
  if (target) {
    args.push("--target", target);
  }
  if (config.get("noWarnings")) {
    args.push("--no-warnings");
  }
  if (config.get("warningsAsErrors")) {
    args.push("-W");
  }
  return args;
}

async function startClient(outputChannel) {
  const config = vscode.workspace.getConfiguration("glsp");
  const pythonPath = (config.get("pythonPath") || "python3").trim() || "python3";
  const serverPath = resolveServerPath(config);

  if (!fs.existsSync(serverPath)) {
    vscode.window.showErrorMessage(
      `glsp: không tìm thấy '${serverPath}'. Hãy cấu hình 'glsp.serverPath' trong VS Code Settings.`
    );
    return;
  }

  const args = buildServerArgs(serverPath, config);
  const serverOptions = {
    command: pythonPath,
    args,
    transport: TransportKind.stdio,
  };

  const clientOptions = {
    documentSelector: [{ scheme: "file", language: "g" }],
    outputChannel,
    synchronize: {
      fileEvents: vscode.workspace.createFileSystemWatcher("**/*.g"),
    },
  };

  client = new LanguageClient(
    "glsp",
    "G Language Server (glsp)",
    serverOptions,
    clientOptions
  );

  await client.start();
}

async function stopClient() {
  if (!client) {
    return;
  }
  const old = client;
  client = null;
  await old.stop();
}

async function activate(context) {
  const outputChannel = vscode.window.createOutputChannel("G Language Server (glsp)");
  context.subscriptions.push(outputChannel);

  context.subscriptions.push(
    vscode.commands.registerCommand("glsp.restartServer", async () => {
      outputChannel.appendLine("[glsp] Đang khởi động lại Language Server...");
      await stopClient();
      await startClient(outputChannel);
      vscode.window.showInformationMessage("Đã khởi động lại G Language Server (glsp).");
    })
  );

  context.subscriptions.push(
    vscode.workspace.onDidChangeConfiguration(async (e) => {
      if (e.affectsConfiguration("glsp")) {
        await stopClient();
        await startClient(outputChannel);
      }
    })
  );

  await startClient(outputChannel);
}

function deactivate() {
  return stopClient();
}

module.exports = { activate, deactivate };
