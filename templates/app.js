
const chat = document.getElementById("chat");
const input = document.getElementById("input");
const send = document.getElementById("send");
const composer = document.getElementById("composer");
const titleEl = document.getElementById("chat-title");

let abortController = null;
let conversations = JSON.parse(localStorage.getItem("nova-conversations") || "[]");
let projects = JSON.parse(localStorage.getItem("ukid-projects") || "[]");
let activeId = localStorage.getItem("nova-active") || null;
let activeProjectFilter = null;
let loadedWorkspaceId = null;
let codingMode = localStorage.getItem("nova-coding-mode") === "true";
let selectedProvider = localStorage.getItem("ukid-provider") || "gemini";
let selectedModel = localStorage.getItem("ukid-model") || "gemini-2.5-flash";
let codingProvider = localStorage.getItem("ukid-coding-provider") || "groq";
let providerCatalog = {};
let firebaseAuthRequired = false;
let firebaseLoginEnabled = false;
let handsFreeEnabled = false;
let speechRecognition = null;
let editingMessage = null;
let pendingAttachments = [];
let editingImage = null;
let imageRotation = 0;
let imageFlipped = false;

const accentPalettes = {
    teal: {
        dark: ["#67d9c1", "#8cebd6", "rgba(103, 217, 193, .12)"],
        light: ["#087f70", "#056b5e", "rgba(8, 127, 112, .10)"]
    },
    violet: {
        dark: ["#a99aff", "#c2b8ff", "rgba(169, 154, 255, .14)"],
        light: ["#7055d8", "#5a43bd", "rgba(112, 85, 216, .10)"]
    },
    blue: {
        dark: ["#75a9ff", "#9ac0ff", "rgba(117, 169, 255, .14)"],
        light: ["#2867d8", "#1f54b4", "rgba(40, 103, 216, .10)"]
    },
    rose: {
        dark: ["#ff8aaa", "#ffa8c0", "rgba(255, 138, 170, .14)"],
        light: ["#c94d76", "#ad3d64", "rgba(201, 77, 118, .10)"]
    }
};

function applyAccentColor(accent) {
    const palette = accentPalettes[accent] || accentPalettes.teal;
    const colors = palette[document.body.classList.contains("light")
        ? "light"
        : "dark"];

    document.documentElement.style.setProperty("--accent", colors[0]);
    document.documentElement.style.setProperty("--accent-hover", colors[1]);
    document.documentElement.style.setProperty("--accent-soft", colors[2]);

    document.querySelectorAll(".accent-swatch").forEach(button => {
        button.setAttribute(
            "aria-pressed",
            String(button.dataset.accent === accent)
        );
    });
}

function applyThemePreference(preference) {
    const prefersDark = window.matchMedia(
        "(prefers-color-scheme: dark)"
    ).matches;
    const useLight = preference === "light" ||
        (preference === "system" && !prefersDark);

    document.body.classList.toggle("light", useLight);
    document.getElementById("theme-select").value = preference;
    applyAccentColor(localStorage.getItem("ukid-accent") || "teal");
}

function setThemePreference(preference) {
    if (!["system", "dark", "light"].includes(preference)) return;

    localStorage.setItem("ukid-theme-preference", preference);
    localStorage.setItem("nova-theme", preference);
    applyThemePreference(preference);
}

function setAccentColor(accent) {
    if (!accentPalettes[accent]) return;

    localStorage.setItem("ukid-accent", accent);
    applyAccentColor(accent);
}

function setChatDensity(density) {
    const selected = density === "compact" ? "compact" : "comfortable";

    document.body.dataset.chatDensity = selected;
    document.getElementById("chat-density").value = selected;
    localStorage.setItem("ukid-chat-density", selected);
}

function setChatWidth(width) {
    const selected = ["wide", "full"].includes(width) ? width : "standard";

    document.body.dataset.chatWidth = selected;
    document.getElementById("chat-width").value = selected;
    localStorage.setItem("ukid-chat-width", selected);
}

const savedTheme = localStorage.getItem("ukid-theme-preference") ||
    localStorage.getItem("nova-theme") ||
    "system";

applyThemePreference(savedTheme);
setChatDensity(localStorage.getItem("ukid-chat-density") || "comfortable");
setChatWidth(localStorage.getItem("ukid-chat-width") || "standard");

const colorScheme = window.matchMedia("(prefers-color-scheme: dark)");
const updateSystemTheme = () => {
    if (localStorage.getItem("ukid-theme-preference") === "system") {
        applyThemePreference("system");
    }
};

if (colorScheme.addEventListener) {
    colorScheme.addEventListener("change", updateSystemTheme);
} else if (colorScheme.addListener) {
    colorScheme.addListener(updateSystemTheme);
}

if (codingMode) {
    document.getElementById("coding-mode").classList.add("selected");
}

document.getElementById("custom-instructions").value =
    localStorage.getItem("ukid-custom-instructions") || "";


/* ==========================================
   1. CONVERSATION STORAGE
========================================== */

function getActive() {
    return conversations.find(item => item.id === activeId);
}

function save() {
    localStorage.setItem("nova-conversations", JSON.stringify(conversations));
    localStorage.setItem("ukid-projects", JSON.stringify(projects));

    if (activeId) {
        localStorage.setItem("nova-active", activeId);
    } else {
        localStorage.removeItem("nova-active");
    }
}

function escapeHtml(value) {
    const div = document.createElement("div");
    div.textContent = value;
    return div.innerHTML;
}

function renderMarkdown(text) {
    if (!window.marked || !window.DOMPurify) {
        return escapeHtml(text);
    }

    return DOMPurify.sanitize(marked.parse(text));
}


/* ==========================================
   2. MESSAGE RENDERING
========================================== */

function renderMessages() {
    const active = getActive();

    if (activeId !== loadedWorkspaceId) {
        document.getElementById("code-editor").value =
            active?.workspaceCode || "";

        loadedWorkspaceId = activeId;
    }

    if (active?.model) {
        selectedProvider = active.provider || selectedProvider;
        selectedModel = active.model;
        syncModelSelectors();
    }

    if (!active || active.messages.length === 0) {
        chat.innerHTML = `
            <div class="empty-chat" id="empty-chat">
                <h1>How can I help?</h1>
                <p>Ask a question, debug code, or explore an idea.</p>
            </div>
        `;

        titleEl.textContent = "New conversation";
        return;
    }

    titleEl.textContent = active.title;

    chat.innerHTML = active.messages.map((message, index) => {
        const body = message.role === "ai"
            ? renderMarkdown(message.text)
            : escapeHtml(message.text);

        const attachments = (message.attachments || [])
            .map(file => `
                <span class="attachment-badge">
                    <i data-lucide="paperclip"></i>
                    ${escapeHtml(file.name)}
                </span>
            `)
            .join("");

        const actions = message.role === "user"
            ? `
                <button
                    class="message-action"
                    type="button"
                    data-message-action="edit"
                    data-message-index="${index}"
                    aria-label="Edit your message"
                >
                    <i data-lucide="pencil"></i> Edit
                </button>
            `
            : `
                <button
                    class="message-action"
                    type="button"
                    data-message-action="copy"
                    data-message-index="${index}"
                    aria-label="Copy response"
                >
                    <i data-lucide="copy"></i> Copy
                </button>

                <button
                    class="message-action"
                    type="button"
                    data-message-action="regenerate"
                    data-message-index="${index}"
                    aria-label="Regenerate response"
                >
                    <i data-lucide="rotate-ccw"></i> Regenerate
                </button>
            `;

        return `
            <div class="message-row ${message.role}">
                <div class="message">
                    ${body}
                    ${attachments}
                    <div class="message-actions">
                        ${actions}
                    </div>
                </div>
            </div>
        `;
    }).join("");

    chat.querySelectorAll("pre").forEach(pre => {
        const button = document.createElement("button");

        button.className = "code-copy";
        button.textContent = "Copy";

        button.onclick = async () => {
            await navigator.clipboard.writeText(
                pre.querySelector("code")?.innerText || ""
            );

            button.textContent = "Copied";

            setTimeout(() => {
                button.textContent = "Copy";
            }, 1200);
        };

        pre.appendChild(button);
    });

    if (window.lucide) {
        lucide.createIcons();
    }

    chat.scrollTop = chat.scrollHeight;
}

chat.addEventListener("click", event => {
    const button = event.target.closest("[data-message-action]");

    if (!button) return;

    const index = Number(button.dataset.messageIndex);

    if (button.dataset.messageAction === "edit") {
        editMessage(index);
    }

    if (button.dataset.messageAction === "copy") {
        copyMessage(index);
    }

    if (button.dataset.messageAction === "regenerate") {
        regenerateMessage(index);
    }
});


/* ==========================================
   3. EDIT AND REGENERATE MESSAGES
========================================== */

function setMessageEditStatus(message) {
    document.getElementById("edit-status-text").textContent = message;
    document.getElementById("edit-status").hidden = false;
}

function clearMessageEditStatus() {
    editingMessage = null;
    document.getElementById("edit-status").hidden = true;
}

function editMessage(index) {
    if (abortController) return;

    const active = getActive();
    const message = active?.messages[index];

    if (!message || message.role !== "user") return;

    editingMessage = {
        conversationId: active.id,
        index
    };

    input.value = message.text;

    const attachmentNote = message.attachments?.length
        ? " Original files are not retained; reattach them before sending."
        : "";

    setMessageEditStatus(
        "Editing creates a new chat branch." + attachmentNote
    );

    resizeInput();
    input.focus();
}

function regenerateMessage(index) {
    if (abortController) return;

    const active = getActive();
    const answer = active?.messages[index];
    const prompt = active?.messages[index - 1];

    if (
        !answer ||
        answer.role !== "ai" ||
        !prompt ||
        prompt.role !== "user"
    ) {
        return;
    }

    if (prompt.attachments?.length) {
        alert(
            "This message used attachments that are not retained. " +
            "Reattach the files and edit the prompt to regenerate it."
        );

        return;
    }

    editingMessage = {
        conversationId: active.id,
        index: index - 1
    };

    input.value = prompt.text;

    setMessageEditStatus(
        "Regenerating this reply in a new chat branch."
    );

    resizeInput();
    sendMessage();
}

function cancelMessageEdit() {
    clearMessageEditStatus();

    input.value = "";

    resizeInput();
    input.focus();
}

async function copyMessage(index) {
    const active = getActive();
    const message = active?.messages[index];

    if (!message) return;

    try {
        await navigator.clipboard.writeText(message.text);
    } catch (error) {
        console.error("Could not copy the message.", error);

        alert(
            "Could not copy this message. " +
            "Check clipboard permissions and try again."
        );
    }
}


/* ==========================================
   4. CONVERSATION LIST
========================================== */

function renderConversations() {
    const query = document.getElementById("search").value.toLowerCase();
    const list = document.getElementById("conversation-list");

    list.innerHTML = "";

    conversations
        .filter(item =>
            !activeProjectFilter ||
            item.projectId === activeProjectFilter
        )
        .filter(item =>
            item.title.toLowerCase().includes(query)
        )
        .sort((a, b) => b.updated - a.updated)
        .forEach(item => {
            const button = document.createElement("button");

            button.className =
                "conversation" +
                (item.id === activeId ? " active" : "");

            button.innerHTML = `
                ${escapeHtml(item.title)}
                <small>
                    ${new Date(item.updated).toLocaleDateString()}
                </small>
            `;

            button.onclick = () => {
                activeId = item.id;

                if (item.projectId) {
                    activeProjectFilter = item.projectId;
                }

                save();
                renderMessages();
                renderProjects();
                renderConversations();

                if (innerWidth <= 760) {
                    toggleSidebar();
                }
            };

            list.appendChild(button);
        });

    renderProjects();
}


/* ==========================================
   5. PROJECT MANAGEMENT
========================================== */

function renderProjects() {
    const list = document.getElementById("project-list");

    list.replaceChildren();

    const all = document.createElement("button");

    all.className =
        "project-link" +
        (!activeProjectFilter ? " active" : "");

    all.innerHTML = `
        <i data-lucide="messages-square"></i>
        <span>All chats</span>
    `;

    all.addEventListener("click", () => {
        activeProjectFilter = null;

        renderMessages();
        renderProjects();
        renderConversations();
    });

    list.appendChild(all);

    projects.forEach(project => {
        const row = document.createElement("div");
        row.className = "project-row";

        const button = document.createElement("button");

        button.className =
            "project-link" +
            (activeProjectFilter === project.id ? " active" : "");

        button.innerHTML = `
            <i data-lucide="folder"></i>
            <span>${escapeHtml(project.name)}</span>
        `;

        button.addEventListener("click", () => {
            selectProject(project.id);
        });

        const edit = document.createElement("button");

        edit.className = "project-edit";
        edit.type = "button";
        edit.title = "Edit project";
        edit.setAttribute("aria-label", `Edit ${project.name}`);

        edit.innerHTML = '<i data-lucide="ellipsis"></i>';

        edit.addEventListener("click", () => {
            editProject(project.id);
        });

        row.append(button, edit);
        list.appendChild(row);
    });

    if (window.lucide) {
        lucide.createIcons();
    }
}

function createProject() {
    const name = prompt("Project name");

    if (!name || !name.trim()) return;

    const project = {
        id: crypto.randomUUID(),
        name: name.trim().slice(0, 60),
        instructions: ""
    };

    projects.push(project);

    activeProjectFilter = project.id;
    activeId = null;

    save();
    renderMessages();
    renderProjects();
    renderConversations();
}

function editProject(projectId) {
    const project = projects.find(item => item.id === projectId);

    if (!project) return;

    const name = prompt("Project name", project.name);

    if (name === null) return;

    const instructions = prompt(
        "Project-specific instructions",
        project.instructions || ""
    );

    if (instructions === null) return;

    project.name = name.trim().slice(0, 60) || project.name;
    project.instructions = instructions.slice(0, 5000);

    save();
    renderProjects();
}

function selectProject(projectId) {
    activeProjectFilter = projectId;

    const projectChats = conversations
        .filter(item => item.projectId === projectId)
        .sort((a, b) => b.updated - a.updated);

    activeId = projectChats[0]?.id || null;

    save();
    renderMessages();
    renderProjects();
    renderConversations();
}


/* ==========================================
   6. CREATE CONVERSATIONS
========================================== */

function ensureConversation(firstMessage) {
    let active = getActive();

    if (!active) {
        active = {
            id: crypto.randomUUID(),
            title: firstMessage.slice(0, 42),
            messages: [],
            updated: Date.now(),
            projectId: activeProjectFilter,
            provider: selectedProvider,
            model: selectedModel
        };

        conversations.unshift(active);
        activeId = active.id;
    }

    return active;
}


/* ==========================================
   7. SEND MESSAGE TO AI BACKEND
========================================== */

async function sendMessage() {
    const message = input.value.trim();

    if (
        (!message && pendingAttachments.length === 0) ||
        abortController
    ) {
        return;
    }

    if (
        firebaseAuthRequired &&
        !window.ukidFirebase?.currentUser
    ) {
        openSettings();

        setAuthStatus(
            "Sign in before sending messages.",
            "error"
        );

        return;
    }

    const attachmentPayload = pendingAttachments;
    const displayText = message || "Please analyze these attachments.";

    let active;

    if (editingMessage) {
        const source = conversations.find(
            item => item.id === editingMessage.conversationId
        );

        const sourceMessage = source?.messages[editingMessage.index];

        if (
            !source ||
            !sourceMessage ||
            sourceMessage.role !== "user"
        ) {
            cancelMessageEdit();

            alert(
                "That message is no longer available to edit. " +
                "Please try again."
            );

            return;
        }

        active = {
            id: crypto.randomUUID(),
            title: displayText.slice(0, 42),

            messages: source.messages
                .slice(0, editingMessage.index)
                .map(item => ({
                    ...item,
                    attachments: item.attachments?.map(
                        file => ({ ...file })
                    )
                })),

            updated: Date.now(),
            projectId: source.projectId,
            provider: selectedProvider,
            model: selectedModel
        };

        conversations.unshift(active);
        activeId = active.id;

        clearMessageEditStatus();
    } else {
        active = ensureConversation(displayText);
    }

    active.provider = selectedProvider;
    active.model = selectedModel;

    const project = projects.find(
        item => item.id === active.projectId
    );

    const customInstructions = [
        localStorage.getItem("ukid-custom-instructions") || "",
        project?.instructions || "",
        getAIIntelligenceContext()
    ]
        .filter(Boolean)
        .join("\n\n")
        .slice(0, 10000);

    active.messages.push({
        role: "user",
        text: displayText,

        attachments: attachmentPayload.map(file => ({
            name: file.name,
            mime_type: file.mime_type
        }))
    });

    active.updated = Date.now();

    input.value = "";
    pendingAttachments = [];

    renderPendingAttachments();
    resizeInput();

    send.disabled = true;
    composer.classList.add("loading");

    renderMessages();
    renderConversations();
    save();

    const loading = document.createElement("div");

    loading.className = "message-row ai";

    loading.innerHTML = `
        <div class="message">
            <span class="typing">
                <i></i><i></i><i></i>
            </span>
        </div>
    `;

    chat.appendChild(loading);
    chat.scrollTop = chat.scrollHeight;

    abortController = new AbortController();

    let replyText = "";

    try {
        const response = await fetch("/chat", {
            method: "POST",

            body: JSON.stringify({
                message,

                mode: codingMode ? "coding" : "general",

                conversation_id: active.id,

                provider: selectedProvider,
                model: selectedModel,

                custom_instructions: customInstructions,

                history: active.messages.slice(0, -1).map(item => ({
                    role: item.role,

                    text: item.text +
                        ((item.attachments || []).length
                            ? "\n[Previous attachments: " +
                              item.attachments.map(file => file.name).join(", ") +
                              "]"
                            : "")
                })),

                attachments: attachmentPayload
            }),

            headers: {
                "Content-Type": "application/json",

                ...(window.ukidFirebase?.currentUser
                    ? {
                        "Authorization":
                            `Bearer ${await window.ukidFirebase.currentUser.getIdToken()}`
                    }
                    : {})
            },

            signal: abortController.signal
        });

        if (!response.ok) {
            const errorData = await response.json().catch(() => null);

            throw new Error(
                errorData?.error ||
                `Request failed (${response.status})`
            );
        }

        if (!response.body) {
            throw new Error(
                "Streaming is unavailable in this browser."
            );
        }

        const reader = response.body.getReader();
        const decoder = new TextDecoder();

        let buffer = "";
        let streamFinished = false;

        const consumeEvent = block => {
            const eventData = block
                .split("\n")
                .filter(line => line.startsWith("data:"))
                .map(line => line.slice(5).trim())
                .join("\n");

            if (!eventData) return;

            const event = JSON.parse(eventData);

            if (event.error) {
                throw new Error(event.error);
            }

            if (typeof event.delta === "string") {
                replyText += event.delta;

                loading.querySelector(".message").textContent = replyText;

                chat.scrollTop = chat.scrollHeight;
            }

            if (event.done) {
                streamFinished = true;
            }
        };

        while (true) {
            const { value, done } = await reader.read();

            buffer += decoder.decode(
                value || new Uint8Array(),
                { stream: !done }
            );

            const blocks = buffer
                .replace(/\r\n/g, "\n")
                .split("\n\n");

            buffer = blocks.pop();

            blocks.forEach(consumeEvent);

            if (done) break;
        }

        if (buffer.trim()) {
            consumeEvent(buffer);
        }

        reader.releaseLock();

        if (!streamFinished) {
            throw new Error(
                "The response stream ended unexpectedly."
            );
        }

        active.messages.push({
            role: "ai",
            text: replyText
        });

        if (handsFreeEnabled) {
            speakReply(replyText);
        }

        const html = extractHtml(replyText);

        if (html) {
            active.workspaceCode = html;

            document.getElementById("code-editor").value = html;

            loadedWorkspaceId = active.id;

            toggleWorkspace(true);
            runPreview();
        }

    } catch (error) {
        if (error.name !== "AbortError") {
            active.messages.push({
                role: "ai",
                text: "⚠️ " + error.message
            });
        }

    } finally {
        loading.remove();

        active.updated = Date.now();

        save();
        renderMessages();
        renderConversations();

        abortController = null;

        send.disabled = false;
        composer.classList.remove("loading");

        input.focus();

        if (
            handsFreeEnabled &&
            !speechSynthesis.speaking
        ) {
            startVoiceRecognition();
        }
    }
}

function stopResponse() {
    if (abortController) {
        abortController.abort();
    }
}


/* ==========================================
   8. NEW CHAT AND INPUT CONTROLS
========================================== */

async function newChat() {
    if (abortController) {
        abortController.abort();
    }

    clearMessageEditStatus();

    activeId = null;

    save();
    renderMessages();
    renderConversations();

    input.focus();

    if (innerWidth <= 760) {
        document.getElementById("sidebar").classList.remove("open");
    }
}

function resizeInput() {
    input.style.height = "auto";

    input.style.height =
        Math.min(input.scrollHeight, 170) + "px";
}

function handleKey(event) {
    if (
        event.key === "Enter" &&
        !event.shiftKey
    ) {
        event.preventDefault();
        sendMessage();
    }
}

function useSuggestion(button) {
    input.value = button.textContent + ": ";

    resizeInput();
    input.focus();
}


/* ==========================================
   9. AI PROVIDER AND MODEL SELECTION
========================================== */

function selectModel(model) {
    selectedModel = model;

    localStorage.setItem("ukid-model", model);

    const active = getActive();

    if (active) {
        active.model = model;
        save();
    }
}

function selectProvider(provider) {
    if (!providerCatalog[provider]?.enabled) return;

    selectedProvider = provider;

    const models = providerCatalog[provider].models;

    selectedModel = models.includes(selectedModel)
        ? selectedModel
        : models[0];

    localStorage.setItem("ukid-provider", selectedProvider);
    localStorage.setItem("ukid-model", selectedModel);

    const active = getActive();

    if (active) {
        active.provider = selectedProvider;
        active.model = selectedModel;

        save();
    }

    syncModelSelectors();
}

function selectCodingProvider(provider) {
    if (!providerCatalog[provider]?.enabled) return;

    codingProvider = provider;

    localStorage.setItem("ukid-coding-provider", provider);

    if (codingMode) {
        selectProvider(provider);
    }
}

function saveCustomInstructions() {
    const value = document
        .getElementById("custom-instructions")
        .value
        .trim();

    localStorage.setItem("ukid-custom-instructions", value);

    document.getElementById("custom-instructions-status")
        .textContent = "Saved for new messages.";
}


/* ==========================================
   10. UKID AI — INTELLIGENCE AND MEMORY
========================================== */

const AI_MEMORY_KEY = "ukid-ai-memory";
const AI_PERSONALITY_KEY = "ukid-ai-personality";

const aiPersonalityInstructions = {
    balanced:
        "Be helpful, accurate, natural and balanced.",

    professional:
        "Use professional language and structured explanations.",

    friendly:
        "Be friendly, warm and conversational.",

    teacher:
        "Teach step by step. Explain difficult concepts clearly and use examples.",

    creative:
        "Be imaginative, creative and original while remaining useful.",

    technical:
        "Give technically detailed answers with accurate terminology.",

    concise:
        "Keep answers short, direct and focused."
};

function loadAIIntelligence() {
    const memoryInput = document.getElementById("ai-memory");
    const personalityInput = document.getElementById("ai-personality");

    if (memoryInput) {
        memoryInput.value =
            localStorage.getItem(AI_MEMORY_KEY) || "";
    }

    if (personalityInput) {
        personalityInput.value =
            localStorage.getItem(AI_PERSONALITY_KEY) || "balanced";
    }
}

function saveAIMemory() {
    const memoryInput = document.getElementById("ai-memory");

    if (!memoryInput) return;

    localStorage.setItem(
        AI_MEMORY_KEY,
        memoryInput.value.trim()
    );

    const status = document.getElementById("ai-memory-status");

    if (status) {
        status.textContent =
            "Saved in this browser. It will be included in new chat requests.";

        status.className = "settings-status success";
    }
}

function clearAIMemory() {
    if (
        !confirm(
            "Clear the personal memory saved in this browser?"
        )
    ) {
        return;
    }

    localStorage.removeItem(AI_MEMORY_KEY);

    const memoryInput = document.getElementById("ai-memory");
    const status = document.getElementById("ai-memory-status");

    if (memoryInput) {
        memoryInput.value = "";
    }

    if (status) {
        status.textContent = "Local personal memory cleared.";
        status.className = "settings-status";
    }
}

function saveAIPersonality() {
    const personalityInput =
        document.getElementById("ai-personality");

    if (!personalityInput) return;

    localStorage.setItem(
        AI_PERSONALITY_KEY,
        personalityInput.value
    );
}

function getAIIntelligenceContext() {
    const personality =
        localStorage.getItem(AI_PERSONALITY_KEY) || "balanced";

    const memory =
        (localStorage.getItem(AI_MEMORY_KEY) || "").trim();

    return [
        "AI RESPONSE STYLE:",

        aiPersonalityInstructions[personality] ||
            aiPersonalityInstructions.balanced,

        "PERSONAL CONTEXT PROVIDED BY THE USER:",

        memory || "No personal context has been provided."
    ].join("\n");
}

loadAIIntelligence();

document.getElementById("ai-personality")
    ?.addEventListener("change", saveAIPersonality);


/* ==========================================
   11. MODEL CATALOG
========================================== */

function syncModelSelectors() {
    const providerSelect =
        document.getElementById("provider-select");

    const modelSelect =
        document.getElementById("model-select");

    if (
        [...providerSelect.options].some(
            option => option.value === selectedProvider
        )
    ) {
        providerSelect.value = selectedProvider;
    }

    const models =
        providerCatalog[selectedProvider]?.models || [];

    modelSelect.replaceChildren();

    models.forEach(model => {
        const option = document.createElement("option");

        option.value = model;
        option.textContent = model;

        modelSelect.appendChild(option);
    });

    if (models.includes(selectedModel)) {
        modelSelect.value = selectedModel;
    }
}

async function loadModels() {
    const response = await fetch("/api/status");

    if (!response.ok) {
        throw new Error("Could not load available models.");
    }

    const data = await response.json();

    providerCatalog = data.providers;

    const providerSelect =
        document.getElementById("provider-select");

    const codingProviderSelect =
        document.getElementById("coding-provider-select");

    providerSelect.replaceChildren();
    codingProviderSelect.replaceChildren();

    Object.entries(providerCatalog).forEach(
        ([provider, config]) => {
            const option = document.createElement("option");

            option.value = provider;

            option.textContent =
                provider === "groq"
                    ? "Groq"
                    : provider === "openrouter"
                        ? "OpenRouter"
                        : "Gemini";

            option.disabled = !config.enabled;

            providerSelect.appendChild(option);
            codingProviderSelect.appendChild(option.cloneNode(true));
        }
    );

    if (!providerCatalog[codingProvider]?.enabled) {
        codingProvider = "groq";
    }

    codingProviderSelect.value = codingProvider;

    const availableProvider =
        providerCatalog[selectedProvider]?.enabled
            ? selectedProvider
            : data.defaultProvider;

    selectedProvider = availableProvider;

    const modelList =
        providerCatalog[selectedProvider]?.models || [];

    if (!modelList.includes(selectedModel)) {
        selectedModel =
            selectedProvider === data.defaultProvider
                ? data.defaultModel
                : modelList[0];
    }

    syncModelSelectors();

    localStorage.setItem("ukid-provider", selectedProvider);
    localStorage.setItem("ukid-model", selectedModel);
}


/* ==========================================
   12. FIREBASE AUTHENTICATION
========================================== */

function setAuthStatus(message, state) {
    const status = document.getElementById("auth-status");

    status.textContent = message;

    status.className =
        "settings-status" + (state ? " " + state : "");
}

function configureUkidAuth(config) {
    firebaseAuthRequired = Boolean(config.authRequired);
    firebaseLoginEnabled = Boolean(config.loginEnabled);

    if (!firebaseLoginEnabled) {
        document.getElementById("auth-form").hidden = true;
        document.getElementById("sign-out-button").hidden = true;

        setAuthStatus(
            firebaseAuthRequired
                ? "Server sign-in is enabled, but Firebase web configuration is missing."
                : "Firebase is not configured yet. Add the Firebase web config and server service account to enable sign-in.",
            "error"
        );

        return;
    }

    setAuthStatus(
        "Firebase is ready. Sign-in protects chat requests; history stays in this browser."
    );

    document.getElementById("auth-form").hidden = false;
}

function updateUkidAuthState(user) {
    const form = document.getElementById("auth-form");

    const signOutButton =
        document.getElementById("sign-out-button");

    if (user) {
        form.hidden = true;
        signOutButton.hidden = false;

        setAuthStatus(
            `Signed in as ${user.email || "Firebase user"}.`,
            "success"
        );
    } else {
        signOutButton.hidden = true;
        form.hidden = !firebaseLoginEnabled;

        if (firebaseLoginEnabled) {
            setAuthStatus("Signed out. Sign in to continue.");
        }
    }
}

function openSettings() {
    document.getElementById("settings-modal")
        .classList.add("open");
}

function closeSettings() {
    document.getElementById("settings-modal")
        .classList.remove("open");
}

async function firebaseEmailSignIn() {
    const email =
        document.getElementById("auth-email").value.trim();

    const password =
        document.getElementById("auth-password").value;

    try {
        await window.ukidFirebase.emailSignIn(email, password);
    } catch (error) {
        setAuthStatus(error.message, "error");
    }
}

async function firebaseEmailSignUp() {
    const email =
        document.getElementById("auth-email").value.trim();

    const password =
        document.getElementById("auth-password").value;

    try {
        await window.ukidFirebase.emailSignUp(email, password);
    } catch (error) {
        setAuthStatus(error.message, "error");
    }
}

async function firebaseGoogleSignIn() {
    try {
        await window.ukidFirebase.googleSignIn();
    } catch (error) {
        setAuthStatus(error.message, "error");
    }
}

async function firebaseSignOut() {
    try {
        await window.ukidFirebase.signOut();
    } catch (error) {
        setAuthStatus(error.message, "error");
    }
}


/* ==========================================
   13. VOICE ASSISTANT
========================================== */

function voiceStatus(message, state) {
    const status = document.getElementById("voice-status");

    status.textContent = message;

    status.className =
        "settings-status" + (state ? " " + state : "");
}

function toggleHandsFree() {
    if (handsFreeEnabled) {
        handsFreeEnabled = false;

        if (speechRecognition) {
            speechRecognition.stop();
        }

        if ("speechSynthesis" in window) {
            speechSynthesis.cancel();
        }

        document.getElementById("handsfree-toggle")
            .setAttribute("aria-pressed", "false");

        voiceStatus("Voice mode is off.");

        return;
    }

    const Recognition =
        window.SpeechRecognition ||
        window.webkitSpeechRecognition;

    if (!Recognition || !("speechSynthesis" in window)) {
        voiceStatus(
            "Hands-free voice is not supported by this browser.",
            "error"
        );

        return;
    }

    handsFreeEnabled = true;

    document.getElementById("handsfree-toggle")
        .setAttribute("aria-pressed", "true");

    speechRecognition = new Recognition();

    speechRecognition.continuous = true;
    speechRecognition.interimResults = false;
    speechRecognition.lang = navigator.language || "en-US";

    speechRecognition.onresult = event => {
        const result =
            event.results[event.results.length - 1];

        if (!result.isFinal) return;

        input.value = result[0].transcript.trim();

        resizeInput();
        sendMessage();
    };

    speechRecognition.onerror = event => {
        if (
            event.error === "not-allowed" ||
            event.error === "service-not-allowed"
        ) {
            handsFreeEnabled = false;

            document.getElementById("handsfree-toggle")
                .setAttribute("aria-pressed", "false");

            voiceStatus(
                "Microphone permission was denied.",
                "error"
            );
        } else if (event.error !== "no-speech") {
            voiceStatus(
                `Voice input error: ${event.error}`,
                "error"
            );
        }
    };

    speechRecognition.onend = () => {
        if (
            handsFreeEnabled &&
            !abortController &&
            !speechSynthesis.speaking
        ) {
            setTimeout(startVoiceRecognition, 400);
        }
    };

    voiceStatus(
        "Listening. Speak naturally; replies will be read aloud.",
        "success"
    );

    startVoiceRecognition();
}

function startVoiceRecognition() {
    if (
        !handsFreeEnabled ||
        !speechRecognition ||
        abortController ||
        speechSynthesis.speaking
    ) {
        return;
    }

    try {
        speechRecognition.start();
    } catch (error) {
        if (error.name !== "InvalidStateError") {
            voiceStatus(error.message, "error");
        }
    }
}

function speakReply(text) {
    if (!handsFreeEnabled) return;

    speechRecognition?.stop();

    const spokenText = text
        .replace(/```[\s\S]*?```/g, " Code block omitted. ")
        .replace(/[`*_>#]/g, "")
        .slice(0, 2500);

    if (!spokenText.trim()) {
        startVoiceRecognition();
        return;
    }

    const utterance =
        new SpeechSynthesisUtterance(spokenText);

    utterance.lang = navigator.language || "en-US";

    utterance.onend = startVoiceRecognition;

    utterance.onerror = () => {
        voiceStatus(
            "Could not read the response aloud.",
            "error"
        );
    };

    speechSynthesis.speak(utterance);
}


/* ==========================================
   14. FILE ATTACHMENTS
========================================== */

const textFileExtensions = new Set([
    "txt", "md", "py", "js", "jsx", "ts", "tsx", "html", "css",
    "json", "xml", "yaml", "yml", "csv", "log", "sql", "sh", "bat",
    "toml", "java", "c", "cpp", "h", "go", "rs", "php", "rb"
]);

const imageMimeTypes = new Set([
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/gif"
]);

async function encodeBytes(bytes) {
    let binary = "";

    const chunkSize = 0x8000;

    for (
        let offset = 0;
        offset < bytes.length;
        offset += chunkSize
    ) {
        binary += String.fromCharCode(
            ...bytes.subarray(offset, offset + chunkSize)
        );
    }

    return btoa(binary);
}

async function addFiles(fileList) {
    for (const file of Array.from(fileList || [])) {
        const extension =
            file.name.split(".").pop().toLowerCase();

        const isImage = imageMimeTypes.has(file.type);

        const isPdf =
            file.type === "application/pdf" ||
            extension === "pdf";

        const isText = textFileExtensions.has(extension);

        if (!isImage && !isPdf && !isText) {
            alert(
                `${file.name}: supported files are images, PDFs, and common text/code files.`
            );

            continue;
        }

        if (
            pendingAttachments.length >= 5 ||
            file.size > 5 * 1024 * 1024 ||
            pendingAttachments.reduce(
                (total, item) => total + item.size,
                0
            ) + file.size > 10 * 1024 * 1024
        ) {
            alert(
                "Attach up to five files, with a 5 MB per-file and 10 MB total limit."
            );

            continue;
        }

        const bytes = new Uint8Array(
            await file.arrayBuffer()
        );

        const mimeType = isImage
            ? file.type
            : (isPdf ? "application/pdf" : "text/plain");

        pendingAttachments.push({
            name: file.name,
            mime_type: mimeType,
            size: file.size,
            data: await encodeBytes(bytes)
        });
    }

    renderPendingAttachments();
}

function renderPendingAttachments() {
    const container =
        document.getElementById("pending-attachments");

    container.replaceChildren();

    pendingAttachments.forEach((file, index) => {
        const pill = document.createElement("div");

        pill.className = "attachment-pill";

        const icon = document.createElement("i");

        icon.dataset.lucide =
            file.mime_type.startsWith("image/")
                ? "image"
                : "file-text";

        const name = document.createElement("span");

        name.textContent = file.name;

        const remove = document.createElement("button");

        remove.type = "button";

        remove.setAttribute(
            "aria-label",
            `Remove ${file.name}`
        );

        remove.innerHTML = '<i data-lucide="x"></i>';

        remove.addEventListener("click", () => {
            pendingAttachments.splice(index, 1);
            renderPendingAttachments();
        });

        pill.append(icon, name, remove);
        container.appendChild(pill);
    });

    if (window.lucide) {
        lucide.createIcons();
    }
}


/* ==========================================
   15. IMAGE EDITOR
========================================== */

function openImageEditor(file) {
    if (!file) return;

    if (
        !imageMimeTypes.has(file.type) ||
        file.size > 10 * 1024 * 1024
    ) {
        alert(
            "Choose a PNG, JPEG, WebP, or GIF image under 10 MB."
        );

        return;
    }

    const url = URL.createObjectURL(file);
    const image = new Image();

    image.onload = () => {
        URL.revokeObjectURL(url);

        editingImage = image;
        editingImageName = file.name;

        imageRotation = 0;
        imageFlipped = false;

        resetImageEdits();

        document.getElementById("image-editor-modal")
            .classList.add("open");
    };

    image.onerror = () => {
        URL.revokeObjectURL(url);

        alert("This image could not be opened.");
    };

    image.src = url;
}

let editingImageName = "image";

function updateImageEdit() {
    if (!editingImage) return;

    const brightness =
        Number(document.getElementById("brightness").value);

    const contrast =
        Number(document.getElementById("contrast").value);

    const saturation =
        Number(document.getElementById("saturation").value);

    const grayscale =
        Number(document.getElementById("grayscale").value);

    document.getElementById("brightness-value").textContent =
        brightness + "%";

    document.getElementById("contrast-value").textContent =
        contrast + "%";

    document.getElementById("saturation-value").textContent =
        saturation + "%";

    document.getElementById("grayscale-value").textContent =
        grayscale + "%";

    const scale = Math.min(
        1,
        2000 / Math.max(
            editingImage.naturalWidth,
            editingImage.naturalHeight
        )
    );

    const width = Math.round(
        editingImage.naturalWidth * scale
    );

    const height = Math.round(
        editingImage.naturalHeight * scale
    );

    const quarterTurn =
        Math.abs(imageRotation % 180) === 90;

    const canvas =
        document.getElementById("image-canvas");

    canvas.width = quarterTurn ? height : width;
    canvas.height = quarterTurn ? width : height;

    const context = canvas.getContext("2d");

    context.filter =
        `brightness(${brightness}%) ` +
        `contrast(${contrast}%) ` +
        `saturate(${saturation}%) ` +
        `grayscale(${grayscale}%)`;

    context.translate(
        canvas.width / 2,
        canvas.height / 2
    );

    context.rotate(
        imageRotation * Math.PI / 180
    );

    context.scale(imageFlipped ? -1 : 1, 1);

    context.drawImage(
        editingImage,
        -width / 2,
        -height / 2,
        width,
        height
    );
}

function rotateImage() {
    imageRotation = (imageRotation + 90) % 360;

    updateImageEdit();
}

function flipImage() {
    imageFlipped = !imageFlipped;

    updateImageEdit();
}

function resetImageEdits() {
    imageRotation = 0;
    imageFlipped = false;

    document.getElementById("brightness").value = 100;
    document.getElementById("contrast").value = 100;
    document.getElementById("saturation").value = 100;
    document.getElementById("grayscale").value = 0;

    updateImageEdit();
}

function closeImageEditor() {
    document.getElementById("image-editor-modal")
        .classList.remove("open");
}

function canvasToBlob() {
    return new Promise((resolve, reject) => {
        document.getElementById("image-canvas").toBlob(
            blob => {
                if (blob) {
                    resolve(blob);
                } else {
                    reject(
                        new Error("Could not export this image.")
                    );
                }
            },
            "image/png"
        );
    });
}

async function downloadEditedImage() {
    const blob = await canvasToBlob();

    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");

    link.href = url;

    link.download =
        `${editingImageName.replace(/\.[^.]+$/, "") || "image"}-edited.png`;

    link.click();

    URL.revokeObjectURL(url);
}

async function useEditedImage() {
    const blob = await canvasToBlob();

    if (
        pendingAttachments.length >= 5 ||
        blob.size > 5 * 1024 * 1024 ||
        pendingAttachments.reduce(
            (total, item) => total + item.size,
            0
        ) + blob.size > 10 * 1024 * 1024
    ) {
        alert(
            "This edited image is too large to attach. " +
            "Save it, or reduce its dimensions and try again."
        );

        return;
    }

    pendingAttachments.push({
        name:
            `${editingImageName.replace(/\.[^.]+$/, "") || "image"}-edited.png`,

        mime_type: "image/png",

        size: blob.size,

        data: await encodeBytes(
            new Uint8Array(await blob.arrayBuffer())
        )
    });

    closeImageEditor();
    renderPendingAttachments();
}


/* ==========================================
   16. CODING MODE
========================================== */

function toggleCodingMode() {
    codingMode = !codingMode;

    localStorage.setItem("nova-coding-mode", codingMode);

    document.getElementById("coding-mode")
        .classList.toggle("selected", codingMode);

    input.placeholder = codingMode
        ? "Ask Ukid AI to build, debug, or review code..."
        : "Message Ukid AI...";

    if (codingMode) {
        if (providerCatalog[codingProvider]?.enabled) {
            selectProvider(codingProvider);
        } else {
            alert(
                `${codingProvider} is not configured. ` +
                "Add its API key in .env to use it for coding."
            );
        }
    }
}


/* ==========================================
   17. CODING WORKSPACE
========================================== */

function toggleWorkspace(forceOpen) {
    const workspace =
        document.getElementById("workspace");

    const shouldOpen =
        typeof forceOpen === "boolean"
            ? forceOpen
            : !workspace.classList.contains("visible");

    workspace.classList.toggle("visible", shouldOpen);

    document.querySelector(".main")
        .classList.toggle("workspace-open", shouldOpen);

    if (
        shouldOpen &&
        !document.getElementById("code-editor").value
    ) {
        document.getElementById("code-editor").value =
            getActive()?.workspaceCode || "";
    }
}

function extractHtml(markdown) {
    const block = markdown.match(
        /```(?:html|htm|xhtml)\s*\n([\s\S]*?)```/i
    );

    if (block) {
        return block[1].trim();
    }

    if (
        /<(!doctype\s+html|html\b)/i.test(markdown) &&
        /<\/html\s*>/i.test(markdown)
    ) {
        return markdown.trim();
    }

    return null;
}

function runPreview() {
    const editor =
        document.getElementById("code-editor");

    const active = getActive();

    if (active) {
        active.workspaceCode = editor.value;
        active.updated = Date.now();

        save();
        renderConversations();
    }

    const csp =
        '<meta http-equiv="Content-Security-Policy" ' +
        'content="default-src \'none\'; ' +
        'script-src \'unsafe-inline\' data:; ' +
        'style-src \'unsafe-inline\'; ' +
        'img-src data: blob:; ' +
        'font-src data:; ' +
        'connect-src \'none\'; ' +
        'form-action \'none\'; ' +
        'base-uri \'none\'">';

    let source = editor.value;

    if (/<head\b[^>]*>/i.test(source)) {
        source = source.replace(
            /<head\b[^>]*>/i,
            match => match + csp
        );

    } else if (/<html\b[^>]*>/i.test(source)) {
        source = source.replace(
            /<html\b[^>]*>/i,
            match => match + "<head>" + csp + "</head>"
        );

    } else {
        source =
            "<!doctype html><html><head>" +
            csp +
            "</head><body>" +
            source +
            "</body></html>";
    }

    document.getElementById("preview-frame").srcdoc = source;
}

async function copyCode() {
    await navigator.clipboard.writeText(
        document.getElementById("code-editor").value
    );
}

function downloadCode() {
    const code =
        document.getElementById("code-editor").value;

    const blob = new Blob(
        [code],
        { type: "text/html;charset=utf-8" }
    );

    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");

    link.href = url;
    link.download = "index.html";

    link.click();

    URL.revokeObjectURL(url);
}


/* ==========================================
   18. THEME AND SIDEBAR
========================================== */

function toggleTheme() {
    setThemePreference(
        document.body.classList.contains("light") ? "dark" : "light"
    );
}

function toggleSidebar() {
    document.getElementById("sidebar")
        .classList.toggle("mobile-open");
}


/* ==========================================
   19. EXPORT AND COPY CONVERSATIONS
========================================== */

function exportConversation() {
    const active = getActive();

    if (!active) return;

    const text = active.messages
        .map(item =>
            `${item.role === "user" ? "You" : "Ukid AI"}:\n${item.text}`
        )
        .join("\n\n");

    const blob = new Blob(
        [text],
        { type: "text/plain;charset=utf-8" }
    );

    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");

    link.href = url;

    link.download =
        `${active.title.replace(/[^a-z0-9]+/gi, "-").slice(0, 30) || "conversation"}.txt`;

    link.click();

    URL.revokeObjectURL(url);
}

async function copyConversation() {
    const active = getActive();

    if (!active) return;

    const text = active.messages
        .map(item =>
            `${item.role === "user" ? "You" : "Ukid AI"}:\n${item.text}`
        )
        .join("\n\n");

    await navigator.clipboard.writeText(text);
}


/* ==========================================
   20. COMMAND PALETTE
========================================== */

// Stage 1 command center: local navigation actions.
// No external service is required for these commands.

const ukidCommands = [
    {
        title: "Start a new conversation",
        detail: "Create a fresh chat",
        icon: "square-pen",
        run: () => newChat()
    },

    {
        title: "Open coding studio",
        detail: "Edit code and run a sandboxed preview",
        icon: "code-2",
        run: () => toggleWorkspace(true)
    },

    {
        title: "Toggle coding mode",
        detail: "Switch between general and coding assistance",
        icon: "terminal",
        run: () => toggleCodingMode()
    },

    {
        title: "Open settings",
        detail: "Account, providers, voice and instructions",
        icon: "settings-2",
        run: () => openSettings()
    },

    {
        title: "Toggle light / dark theme",
        detail: "Change the workspace appearance",
        icon: "sun-moon",
        run: () => toggleTheme()
    },

    {
        title: "Enable hands-free voice",
        detail: "Start or stop voice conversation",
        icon: "mic",
        run: () => toggleHandsFree()
    },

    {
        title: "Export current conversation",
        detail: "Save this chat as a text file",
        icon: "download",
        run: () => exportConversation()
    },

    {
        title: "Copy current conversation",
        detail: "Copy all messages to clipboard",
        icon: "copy",
        run: () => copyConversation()
    },

    {
        title: "Create a project",
        detail: "Organize chats into a project",
        icon: "folder-plus",
        run: () => createProject()
    }
];

let commandIndex = 0;

function showUkidToast(message) {
    const toast = document.getElementById("ukid-toast");

    if (!toast) return;

    toast.textContent = message;
    toast.classList.add("visible");

    clearTimeout(showUkidToast.timer);

    showUkidToast.timer = setTimeout(() => {
        toast.classList.remove("visible");
    }, 2200);
}

function openCommandPalette() {
    const overlay =
        document.getElementById("command-overlay");

    overlay.classList.add("open");

    const search =
        document.getElementById("command-search");

    search.value = "";

    filterCommands("");

    requestAnimationFrame(() => search.focus());
}

function closeCommandPalette() {
    document.getElementById("command-overlay")
        .classList.remove("open");
}

function filterCommands(query) {
    const normalized = query.trim().toLowerCase();

    const matches = ukidCommands.filter(item =>
        (item.title + " " + item.detail)
            .toLowerCase()
            .includes(normalized)
    );

    commandIndex = Math.min(
        commandIndex,
        Math.max(0, matches.length - 1)
    );

    const list =
        document.getElementById("command-list");

    list.replaceChildren();

    if (!matches.length) {
        const empty = document.createElement("div");

        empty.className = "command-empty";

        empty.textContent =
            "No matching actions. Try another search.";

        list.appendChild(empty);

        return;
    }

    matches.forEach((item, index) => {
        const button = document.createElement("button");

        button.type = "button";
        button.className = "command-item";

        button.setAttribute(
            "aria-selected",
            String(index === commandIndex)
        );

        const icon = document.createElement("i");

        icon.dataset.lucide = item.icon;

        const textWrap = document.createElement("span");

        textWrap.innerHTML = `
            <strong>${escapeHtml(item.title)}</strong>
            <small>${escapeHtml(item.detail)}</small>
        `;

        button.append(icon, textWrap);

        button.addEventListener("click", () => {
            runUkidCommand(item);
        });

        list.appendChild(button);
    });

    if (window.lucide) {
        lucide.createIcons();
    }
}

function runUkidCommand(item) {
    closeCommandPalette();

    try {
        item.run();
    } catch (error) {
        showUkidToast(
            error.message || "Action could not be completed."
        );
    }
}

function handleCommandKeys(event) {
    const query = document
        .getElementById("command-search")
        .value
        .trim()
        .toLowerCase();

    const matches = ukidCommands.filter(item =>
        (item.title + " " + item.detail)
            .toLowerCase()
            .includes(query)
    );

    if (event.key === "Escape") {
        closeCommandPalette();
        return;
    }

    if (
        event.key === "ArrowDown" ||
        event.key === "ArrowUp"
    ) {
        event.preventDefault();

        commandIndex =
            (
                commandIndex +
                (event.key === "ArrowDown" ? 1 : -1) +
                matches.length
            ) % Math.max(1, matches.length);

        filterCommands(query);

        document
            .querySelectorAll(".command-item")[commandIndex]
            ?.scrollIntoView({ block: "nearest" });
    }

    if (
        event.key === "Enter" &&
        matches[commandIndex]
    ) {
        event.preventDefault();

        runUkidCommand(matches[commandIndex]);
    }
}


/* ==========================================
   21. INITIALIZE APPLICATION
========================================== */

loadModels().catch(error => {
    console.error(error);

    const select =
        document.getElementById("model-select");

    select.disabled = true;
    select.title = error.message;
});

renderMessages();
renderConversations();

input.focus();


/* ==========================================
   22. GLOBAL KEYBOARD SHORTCUTS
========================================== */

window.addEventListener("keydown", event => {
    if (
        (event.ctrlKey || event.metaKey) &&
        event.key.toLowerCase() === "k"
    ) {
        event.preventDefault();
        newChat();
    }

    if (
        (event.ctrlKey || event.metaKey) &&
        event.shiftKey &&
        event.key.toLowerCase() === "p"
    ) {
        event.preventDefault();
        openCommandPalette();
    }

    if (event.key === "Escape") {
        closeCommandPalette();
        closeSettings();
        closeImageEditor();
    }
});


/* ==========================================
   23. CODE EDITOR EVENTS
========================================== */

document.getElementById("code-editor")
    .addEventListener("input", () => {
        const active = getActive();

        if (active) {
            active.workspaceCode =
                document.getElementById("code-editor").value;

            save();
        }
    });

document.getElementById("code-editor")
    .addEventListener("keydown", event => {
        if (event.key === "Tab") {
            event.preventDefault();

            const editor = event.currentTarget;

            const start = editor.selectionStart;
            const end = editor.selectionEnd;

            editor.setRangeText(
                "  ",
                start,
                end,
                "end"
            );

            editor.dispatchEvent(new Event("input"));

        } else if (
            (event.ctrlKey || event.metaKey) &&
            event.key === "Enter"
        ) {
            event.preventDefault();
            runPreview();
        }
    });


/* ==========================================
   24. FIREBASE CONNECTION BRIDGE
========================================== */

window.configureUkidAuth = configureUkidAuth;

window.updateUkidAuthState = updateUkidAuthState;

window.firebaseInitFailed = message => {
    document.getElementById("auth-form").hidden = true;

    setAuthStatus(
        `Firebase could not initialize: ${message}`,
        "error"
    );
};


/* ==========================================
   25. ICON INITIALIZATION
========================================== */

if (window.lucide) {
    lucide.createIcons();
}

document.addEventListener("visibilitychange", () => {
    if (
        document.visibilityState === "visible" &&
        window.lucide
    ) {
        lucide.createIcons();
    }
});
