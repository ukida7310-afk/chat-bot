# Ukid AI Companion for VS Code

The extension sends your prompt and, optionally, the selected editor text to
your Ukid AI server. Treat selected code as data sent to that server.

## Run from this workspace

1. Start Ukid AI on `http://127.0.0.1:5002`.
2. Open `vscode-extension` as a VS Code extension project.
3. Press **F5** to launch the Extension Development Host.
4. Run **Ukid AI: Ask a Question** or select code and run
   **Ukid AI: Ask About Selection** from the Command Palette.
5. To use another server, set `ukidAi.serverUrl` in VS Code settings.

The extension uses the app's `/chat` streaming API, requests the Advanced
model, and marks editor requests temporary so they are not saved to chat
history. No provider tokens are stored by the extension.
