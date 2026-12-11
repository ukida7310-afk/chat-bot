# Deploying Ukid AI

## Required configuration

Keep credentials in a private `.env` file for local Docker use or in the host's
secret manager for a hosted deployment. Do not commit `.env` or copy it into an
image. If you do not already have a `.env`, use `.env.example` as a template.

Set:

- `APP_ENV=production`
- `SECRET_KEY` to a unique random value
- `GEMINI_API_KEY` to the Gemini API key
- `COOKIE_SECURE=true` when serving the app over HTTPS

Optional model configuration:

- `GEMINI_FAST_MODEL` for short, routine conversations
- `GEMINI_ADVANCED_MODEL` for coding, detailed answers, attachments, and complex tasks
- `GROQ_MODEL` for website and App Studio text generation (defaults to `llama-3.1-8b-instant`)
- `OPENROUTER_MODEL` for coding tasks (defaults to `recursive/flint-v1.1:free`)
- `GEMINI_IMAGE_MODEL` for image generation and editing (defaults to the fast `gemini-3.1-flash-lite-image`)
- `GEMINI_SPEECH_MODEL` for text-to-speech
- `GEMINI_VIDEO_MODEL` for short video generation
- `GEMINI_TRANSCRIPTION_MODEL` for audio transcription
- `GEMINI_LIVE_MODEL` for real-time voice and video chat

Ukid AI automatically chooses the fast or advanced model based on request
complexity; users can also choose Fast or Advanced in Settings. `.env` files
and common credential/key files are rejected in the browser before they are
read and again at the server upload boundary.

When configured, Website Builder and App Studio use Groq, coding/review/debug
tasks use OpenRouter, and other requests stay on Gemini. If Gemini quiz
generation fails and `GROQ_API_KEY` is configured, quiz generation retries
with Groq's JSON mode. Media requests and requests needing Gemini Search or
code execution stay on Gemini. A selected provider failure before any answer
text is produced falls back to Gemini; a partially streamed answer is not
retried to avoid duplicating output. Set
`GROQ_API_KEY` and `OPENROUTER_API_KEY` in the private `.env` to enable those
routes. Provider model availability, rate limits, and pricing depend on each
provider account; review them before use, even when a model name contains
`:free`.

The Connected Apps chat mode can use GitHub, Slack, Notion, and Google
Workspace through their stdio MCP servers. Configure only the credentials for
the integrations you want to enable: `GITHUB_TOKEN`, `SLACK_BOT_TOKEN` and
`SLACK_TEAM_ID`, `NOTION_TOKEN`, or `GOOGLE_CLIENT_ID` and
`GOOGLE_CLIENT_SECRET` (the Google OAuth aliases used by the integrations hub
are accepted too). Node.js (`npx`) is required for GitHub, Slack, and Notion;
`uvx` is required for Google Workspace. Restart the app after changing its
private `.env`. The Connected Apps menu reports missing configuration names
without exposing credential values. MCP child processes receive only their
own integration credentials and safe process-path variables, not the Gemini,
Groq, or OpenRouter API keys.

Connected Apps read-only tools can run directly. Write and unknown tools pause
for an in-chat confirmation showing the server, tool, and arguments; the tool
is not called unless that user approves. Approval tickets expire after three
minutes. This chat-mode workflow is separate from the OAuth-based Settings >
Integrations hub.

Quizzes, flashcards, and the structured presentation planner use
`gemini-3.5-flash-lite`, regardless of the model preference. Quizzes retry with
Groq when Gemini fails and `GROQ_API_KEY` is configured. Flashcards and
presentations do not fall back to a paid model if free-tier quota is
unavailable; presentations offer a JSON download and flashcard hints are
optional. Music generation is disabled because Lyria 3.5 is not included in
the Gemini free tier.

Generate a secret locally without printing any other environment values:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

The app refuses to start in production without a persistent secret, secure
session cookies, and a Gemini API key. The key stays on the server. Chat uses
Gemini's Google Search and URL Context tools for current web research and
supported page reading, and displays citations returned by Gemini. `/ready`
checks database availability and Gemini configuration without returning
credentials. It does not contact the Gemini API.

The AI tools gallery includes tap-to-reveal flashcards, step-by-step math help,
email and document drafting, resume and cover-letter help, study planning, and
web research with source comparison. The Creator tab provides image, website,
speech, writing, study-set, news-brief, structured presentation planning, and App
Studio workflows. Website Builder streams a self-contained HTML site that can be
previewed in chat and downloaded as a ZIP with static-hosting instructions;
it does not deploy to a hosting provider or request deployment credentials.
App Studio generates a frontend-only, three-file app
(`index.html`, `styles.css`, and `app.js`) with a sandboxed in-browser preview
and ZIP export. Preview disables network requests and access to the parent app.
The ZIP can be hosted as a static site, but generated apps are not automatically
deployed and do not include a backend, authentication, or database. Saved chat
history is encrypted in the browser with AES-GCM by default; this is encryption
at rest, not end-to-end encryption, because prompts and attachments are still
sent to Gemini. New server-side message persistence and Gemini stateful storage
are disabled while this option is enabled. Existing server records are not
removed automatically, and clearing browser site data removes the local key
needed to read the archive.
Research uses Gemini Google Search and URL Context for current, cited sources;
this retrieves information at request time and does not train or fine-tune the
underlying model. File analysis supports PDFs; modern and legacy Microsoft
Office and OpenDocument files; EPUB, RTF, and notebooks; UTF-8 text, structured
text, and source formats; JPEG, PNG, WebP, GIF, HEIC, and HEIF images; common
MP3, WAV, AIFF, AAC, OGG, and FLAC audio; and common MP4, MPEG, MOV, AVI, FLV,
WebM, WMV, and 3GPP video. Gemini processes supported Office files directly, so
no local Office converter is required. Uploads are limited to five files and
10 MB total; unsupported binary formats and environment or credential files
are rejected.

Each successful image generation consumes one of the app's monthly image
allowances; failed generations release the reservation. Gemini
image-model usage is billed separately by Google and requires model access and
billing on the configured API project. The default 1K Flash Lite image model is
the low-latency option; see Google's [Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing)
before enabling paid image generation.

## App integrations and VS Code companion

The Settings > Integrations hub supports Google Calendar, Google Drive, Gmail,
Microsoft 365, GitHub, Slack, Notion, and Spotify. Each provider requires its
own OAuth application registration and server-side credentials. Configure these
environment variables without placing their values in frontend code:

- Google: `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`
- Microsoft: `MICROSOFT_OAUTH_CLIENT_ID`, `MICROSOFT_OAUTH_CLIENT_SECRET`,
  and optionally `MICROSOFT_OAUTH_TENANT` (defaults to `common`)
- GitHub: `GITHUB_OAUTH_CLIENT_ID`, `GITHUB_OAUTH_CLIENT_SECRET`
- Slack: `SLACK_OAUTH_CLIENT_ID`, `SLACK_OAUTH_CLIENT_SECRET`
- Notion: `NOTION_OAUTH_CLIENT_ID`, `NOTION_OAUTH_CLIENT_SECRET`
- Spotify: `SPOTIFY_OAUTH_CLIENT_ID`, `SPOTIFY_OAUTH_CLIENT_SECRET`

Set each provider's OAuth callback URL to
`https://<your-host>/api/integrations/callback`. For local development, use
`http://127.0.0.1:5002/api/integrations/callback` and start the app on port
5002. Set `PUBLIC_BASE_URL` to the public origin when running behind a proxy.
The settings hub reports setup-required until both credentials are present.
Provider access tokens and refresh tokens are AES-GCM encrypted in SQLite
using the app's `SECRET_KEY`; losing or changing that key means users must
reconnect their providers. Disconnect removes the local encrypted token;
revoke the app's consent separately in the provider's account settings.

The hub offers scoped list/search actions plus calendar events, email, Drive
files, GitHub issues, Slack messages, Notion pages, and Spotify playback
actions. The app only sends a provider write action after the user checks its
confirmation box and clicks Run action. Provider-specific permissions and
account access still apply. Integration actions are initiated from the hub;
the chat model does not silently execute external app actions.

The VS Code companion source is in `vscode-extension/`. Open that folder in
VS Code, press F5 to launch an Extension Development Host, then run
**Ukid AI: Ask a Question** or **Ukid AI: Ask About Selection**. The extension
uses the local app's streaming chat endpoint and can be configured with
`ukidAi.serverUrl`. Selected editor text is sent to the configured Ukid AI
server as a temporary request.

## Message credits and sign-in

All browsers and accounts have unlimited app message credits. Image and website
generation is capped at 300 generations of each type per browser per calendar
month; a short-term request-rate limit still protects the service. This app uses Firebase Authentication with Google sign-in. Enable Google under
Firebase Authentication's sign-in providers and authorize the local hostname
you use (`localhost` or `127.0.0.1`). The Firebase web-app configuration for
`chatbot-48807` is bundled in `app.py`. The server verifies ID tokens against
that Firebase project using Google's public signing certificates, so no
service-account credential is needed for sign-in. This validates token
signatures and project claims but does not check token revocation or disabled
accounts; that requires Firebase Admin credentials. Verify setup by checking
that `/api/config` reports `firebaseAuthEnabled: true`. If the browser reports
`auth/api-key-not-valid`, replace the public web-app config with the current
values from Firebase Console and check the API key's Identity Toolkit/API
restrictions.

Live voice uses a short-lived Gemini token. Guests spend one message credit per
Live session; signed-in accounts do not use message credits. The browser asks
for microphone permission when a session starts, and camera sharing remains
off unless selected.

Settings can choose a default mode for new chats, whether earlier messages are
sent as context, a Gemini voice for Live and generated speech, and a browser
voice and speed for read-aloud replies. Browser notifications are optional,
require browser permission, and only appear for completed or failed requests
while the page is hidden.

## Docker Compose

With Docker installed and the required values set in `.env`, build and start:

```powershell
docker compose up --build -d
```

Open `http://localhost:8000` for local testing. For a public deployment, put the
container behind an HTTPS-enabled reverse proxy or hosting platform and keep
`COOKIE_SECURE=true`. The named `ukid-data` volume preserves SQLite data across
container replacements.

Check service and readiness:

```powershell
docker compose ps
Invoke-RestMethod http://localhost:8000/ready
```

View logs with `docker compose logs -f ukid-ai`. Do not paste logs containing
private configuration into public issues.

## Deployment limits

This package is configured as a single-instance container using SQLite and an
in-process request limiter. Keep one app replica and back up the `ukid-data`
volume. Before running multiple replicas, migrate persistence to a shared
database and move rate limiting to a shared service. Sign-in remains disabled
only if Firebase token verification cannot initialize.
