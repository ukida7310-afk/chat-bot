const vscode = require("vscode");
const { randomUUID } = require("node:crypto");

function activate(context) {
    const output = vscode.window.createOutputChannel("Ukid AI");
    context.subscriptions.push(output);

    context.subscriptions.push(
        vscode.commands.registerCommand("ukidAi.ask", async () => {
            const prompt = await vscode.window.showInputBox({
                prompt: "What would you like Ukid AI to help with?",
                placeHolder: "Ask a coding question…"
            });
            if (prompt?.trim()) await askUkid(context, output, prompt.trim());
        }),
        vscode.commands.registerCommand("ukidAi.askSelection", async () => {
            const editor = vscode.window.activeTextEditor;
            const selection = editor?.document.getText(editor.selection).trim();
            if (!selection) {
                vscode.window.showInformationMessage(
                    "Select some code or text first."
                );
                return;
            }
            const prompt = await vscode.window.showInputBox({
                prompt: "What should Ukid AI do with the selection?",
                placeHolder: "Explain, review, or improve this code…",
                value: "Explain this selection."
            });
            if (prompt?.trim()) {
                await askUkid(context, output, prompt.trim(), selection);
            }
        })
    );
}

async function askUkid(context, output, prompt, selection = "") {
    const baseUrl = vscode.workspace.getConfiguration("ukidAi").get(
        "serverUrl",
        "http://127.0.0.1:5002"
    );
    let endpoint;
    try {
        endpoint = new URL("/chat", baseUrl);
    } catch {
        vscode.window.showErrorMessage("Ukid AI server URL is invalid.");
        return;
    }

    const message = selection
        ? `${prompt}\n\nSelected content:\n\`\`\`\n${selection.slice(0, 40000)}\n\`\`\``
        : prompt;
    const requestBody = {
        message,
        mode: "coding",
        task_mode: "code",
        conversation_id: `vscode-${randomUUID()}`,
        history: [],
        attachments: [],
        stateful: false,
        encrypted_history: true,
        temporary: true,
        reset_stateful: false,
        model_preference: "advanced",
        response_length: "standard",
        tone_preset: "professional",
        preferred_language: "auto",
        reading_level: "technical",
        style_examples: "",
        terminology_glossary: "",
        include_summary: false
    };

    output.clear();
    output.show(true);
    output.appendLine("Ukid AI is thinking…");
    try {
        await vscode.window.withProgress({
            location: vscode.ProgressLocation.Notification,
            title: "Ukid AI",
            cancellable: true
        }, async (progress, token) => {
            const controller = new AbortController();
            token.onCancellationRequested(() => controller.abort());
            const response = await fetch(endpoint, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(requestBody),
                signal: controller.signal
            });
            if (!response.ok) {
                const error = await response.json().catch(() => ({}));
                throw new Error(
                    error.error || `Ukid AI returned HTTP ${response.status}.`
                );
            }
            if (!response.body) {
                throw new Error("The server did not provide a streaming response.");
            }
            output.clear();
            const reader = response.body.getReader();
            const decoder = new TextDecoder();
            let buffer = "";
            while (true) {
                const { value, done } = await reader.read();
                buffer += decoder.decode(value || new Uint8Array(), {
                    stream: !done
                });
                const events = buffer.split(/\r?\n\r?\n/);
                buffer = events.pop() || "";
                for (const event of events) {
                    const data = event.split(/\r?\n/)
                        .filter(line => line.startsWith("data:"))
                        .map(line => line.slice(5).trim())
                        .join("\n");
                    if (!data) continue;
                    const result = JSON.parse(data);
                    if (result.error) throw new Error(result.error);
                    if (typeof result.delta === "string") {
                        output.append(result.delta);
                        progress.report({ message: "Receiving response…" });
                    }
                }
                if (done) break;
            }
        });
    } catch (error) {
        output.appendLine(`\n\nError: ${error.message}`);
        vscode.window.showErrorMessage(
            `Ukid AI request failed: ${error.message}`
        );
    }
}

function deactivate() {}

module.exports = { activate, deactivate };
