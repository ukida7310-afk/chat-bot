import asyncio
import base64
import hashlib
import json
import os
import sqlite3
import tempfile
import unittest
import urllib.parse
import zipfile
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

import app


class FakeInteractions:
    def __init__(self):
        self.calls = []
        self.output_text = '{"ok": true}'
        self.stream_steps = []
        self.usage = None

    def create(self, **options):
        self.calls.append(options)
        if options.get("stream"):
            interaction = SimpleNamespace(
                id="test-interaction-id",
                status="completed",
                steps=self.stream_steps,
                usage=self.usage
            )
            return [
                SimpleNamespace(
                    event_type="interaction.created",
                    interaction=interaction
                ),
                SimpleNamespace(
                    event_type="step.delta",
                    delta=SimpleNamespace(type="text", text="Hello from Gemini.")
                ),
                SimpleNamespace(
                    event_type="interaction.completed",
                    interaction=interaction
                )
            ]
        return type("Interaction", (), {
            "output_text": self.output_text,
            "steps": [],
            "output_video": SimpleNamespace(
                data=b"\x00\x00\x00\x18ftypmp42",
                uri=None,
                mime_type="video/mp4"
            )
        })()


class FakeGeminiClient:
    def __init__(self):
        self.interactions = FakeInteractions()
        self.auth_tokens = FakeAuthTokens()


class FakeAuthTokens:
    def __init__(self):
        self.calls = []

    def create(self, **options):
        self.calls.append(options)
        return SimpleNamespace(name="test-ephemeral-token")


class FakeOAuthResponse:
    def __init__(self, value):
        self.value = json.dumps(value).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def read(self, size=-1):
        return self.value[:size] if size >= 0 else self.value


class AdvancedToolTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeGeminiClient()
        self.client_patch = patch.object(app, "gemini_client", self.client)
        self.save_patch = patch.object(app, "save_message")
        self.provider_keys_patch = patch.multiple(
            app,
            GROQ_API_KEY="",
            OPENROUTER_API_KEY=""
        )
        self.client_patch.start()
        self.save_patch.start()
        self.provider_keys_patch.start()
        self.addCleanup(self.client_patch.stop)
        self.addCleanup(self.save_patch.stop)
        self.addCleanup(self.provider_keys_patch.stop)
        self.http = app.app.test_client()

    def post_tool(self, feature, **fields):
        return self.http.post("/api/generate", json={
            "feature": feature,
            "message": "Test prompt",
            "conversation_id": "test-conversation",
            **fields
        })

    def test_identity_questions_return_ukid_ai_without_a_model_call(self):
        for question in (
            "Who are you?",
            "What is your name?",
            "Tell me who you are",
        ):
            with self.subTest(question=question):
                response = self.http.post("/chat", json={
                    "message": question,
                    "history": [],
                    "attachments": [],
                    "temporary": True
                }, buffered=True)
                self.assertEqual(response.status_code, 200)
                self.assertIn("I am Ukid AI.", response.get_data(as_text=True))
        self.assertEqual(self.client.interactions.calls, [])

    def test_text_provider_selection_routes_assigned_tasks_only(self):
        with (
            patch.object(app, "GROQ_API_KEY", "groq-test-key"),
            patch.object(app, "OPENROUTER_API_KEY", "openrouter-test-key")
        ):
            groq = app._select_text_provider(
                "general", "website", [], []
            )
            quiz = app._select_text_provider(
                "general", "quiz", [], []
            )
            openrouter = app._select_text_provider(
                "coding", "code", [], []
            )
            self.assertEqual(groq["name"], "groq")
            self.assertEqual(quiz["name"], "groq")
            self.assertEqual(openrouter["name"], "openrouter")
            self.assertIsNone(app._select_text_provider(
                "general", "chat", [], []
            ))
            self.assertIsNone(app._select_text_provider(
                "coding", "code", [{"type": "image"}], []
            ))
            self.assertIsNone(app._select_text_provider(
                "coding", "code", [], [{"type": "google_search"}]
            ))

    def test_mcp_server_configuration_does_not_forward_provider_secrets(self):
        test_environment = {
            "GITHUB_TOKEN": "github-test-token",
            "SLACK_BOT_TOKEN": "",
            "SLACK_TEAM_ID": "",
            "NOTION_TOKEN": "",
            "GOOGLE_CLIENT_ID": "",
            "GOOGLE_CLIENT_SECRET": "",
            "GOOGLE_OAUTH_CLIENT_ID": "",
            "GOOGLE_OAUTH_CLIENT_SECRET": "",
            "GEMINI_API_KEY": "gemini-secret",
            "GROQ_API_KEY": "groq-secret",
            "OPENROUTER_API_KEY": "openrouter-secret"
        }
        with (
            patch.dict(os.environ, test_environment),
            patch.object(
                app.shutil,
                "which",
                side_effect=lambda command: "C:\\tools\\npx.cmd"
                if command == "npx" else None
            )
        ):
            servers, _ = app._mcp_server_configurations()

        self.assertEqual([name for name, _ in servers], ["GitHub"])
        child_environment = servers[0][1].env
        self.assertEqual(
            child_environment["GITHUB_PERSONAL_ACCESS_TOKEN"],
            "github-test-token"
        )
        self.assertNotIn("GEMINI_API_KEY", child_environment)
        self.assertNotIn("GROQ_API_KEY", child_environment)
        self.assertNotIn("OPENROUTER_API_KEY", child_environment)

    def test_mcp_unknown_tools_require_approval(self):
        self.assertFalse(app._mcp_tool_requires_confirmation(
            "search_issues", "Searches issues without changing them."
        ))
        self.assertTrue(app._mcp_tool_requires_confirmation(
            "create_issue", "Creates an issue."
        ))
        self.assertTrue(app._mcp_tool_requires_confirmation(
            "perform_action", "Performs an external operation."
        ))

    def test_mcp_write_tool_waits_for_approval_before_execution(self):
        class FakeMcpSession:
            def __init__(self):
                self.called = False

            async def list_tools(self, cursor=None, *, params=None):
                return SimpleNamespace(tools=[
                    SimpleNamespace(
                        name="create_issue",
                        description="Create an issue."
                    )
                ])

            async def call_tool(
                self, name, arguments=None, read_timeout_seconds=None,
                progress_callback=None, *, meta=None
            ):
                self.called = True
                return app.mcp_types.CallToolResult(
                    content=[app.mcp_types.TextContent(
                        type="text",
                        text="Created."
                    )]
                )

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(
                app, "DATABASE_PATH",
                os.path.join(directory, "mcp.sqlite")
            ):
                app.initialize_database()
                session = FakeMcpSession()
                events = app.queue.Queue()
                wrapper = app.ConfirmingMcpClientSession(
                    session,
                    "GitHub",
                    "request-id",
                    "guest_test",
                    events
                )

                async def verify_approval_gate():
                    await wrapper.list_tools()
                    tool_call = asyncio.create_task(wrapper.call_tool(
                        "create_issue",
                        {"title": "Test"}
                    ))
                    event = await asyncio.to_thread(
                        events.get, True, 2
                    )
                    self.assertEqual(event["tool"], "create_issue")
                    self.assertFalse(session.called)
                    ticket_hash = hashlib.sha256(
                        event["ticket"].encode("utf-8")
                    ).hexdigest()
                    connection = app.get_db()
                    try:
                        connection.execute("""
                            UPDATE mcp_pending_actions
                            SET status = 'approved'
                            WHERE ticket_hash = ?
                        """, (ticket_hash,))
                        connection.commit()
                    finally:
                        connection.close()

                    await tool_call
                    self.assertTrue(session.called)

                asyncio.run(verify_approval_gate())

    def test_connected_chat_reports_missing_mcp_configuration_safely(self):
        empty_credentials = {
            "GITHUB_TOKEN": "",
            "SLACK_BOT_TOKEN": "",
            "SLACK_TEAM_ID": "",
            "NOTION_TOKEN": "",
            "GOOGLE_CLIENT_ID": "",
            "GOOGLE_CLIENT_SECRET": "",
            "GOOGLE_OAUTH_CLIENT_ID": "",
            "GOOGLE_OAUTH_CLIENT_SECRET": ""
        }
        with (
            patch.dict(os.environ, empty_credentials),
            patch.object(app.shutil, "which", return_value=None),
            patch.object(app, "delete_gemini_interaction_id")
        ):
            response = self.http.post("/chat", json={
                "message": "List my recent GitHub issues.",
                "task_mode": "connected",
                "temporary": True,
                "history": [],
                "attachments": []
            })

        self.assertEqual(response.status_code, 503)
        self.assertIn("GITHUB_TOKEN", response.json["missing_configuration"])
        response_text = json.dumps(response.json)
        self.assertNotIn("gemini-secret", response_text)
        self.assertNotIn("github-test-token", response_text)

    def test_connected_chat_stream_uses_mcp_sessions_without_starting_servers(self):
        class FakeMcpSession:
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc_value, traceback):
                return False

            async def initialize(self):
                return None

            async def list_tools(self, cursor=None, *, params=None):
                return SimpleNamespace(tools=[])

        class FakeAsyncModels:
            async def generate_content(self, **options):
                self.options = options
                await options["config"].tools[0].list_tools()
                return SimpleNamespace(text="Connected apps are ready.")

        class FakeConnectedClient:
            def __init__(self):
                self.models = FakeAsyncModels()
                self.aio = self

            async def __aenter__(self):
                return SimpleNamespace(models=self.models)

            async def __aexit__(self, exc_type, exc_value, traceback):
                return False

            def close(self):
                return None

        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def fake_stdio_context(parameters):
            yield None, None

        client = FakeConnectedClient()
        server_parameters = app.StdioServerParameters(
            command="unused",
            args=[],
            env={}
        )
        with (
            patch.object(app, "gemini_client", client),
            patch.object(app.genai, "Client", return_value=client),
            patch.object(
                app, "_mcp_server_configurations",
                return_value=([("GitHub", server_parameters)], [])
            ),
            patch.object(app, "delete_gemini_interaction_id"),
            patch.object(app, "stdio_client", fake_stdio_context),
            patch.object(app, "ClientSession", return_value=FakeMcpSession())
        ):
            response = self.http.post("/chat", json={
                "message": "List my recent GitHub issues.",
                "task_mode": "connected",
                "temporary": True,
                "history": [],
                "attachments": []
            }, buffered=True)

        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Connected apps are ready.", body)
        self.assertEqual(client.models.options["config"].tools[0].__class__,
                         app.ConfirmingMcpClientSession)

    def test_mcp_confirmation_is_one_time_and_user_scoped(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(
                app, "DATABASE_PATH",
                os.path.join(directory, "mcp.sqlite")
            ):
                app.initialize_database()
                with self.http.session_transaction() as browser_session:
                    browser_session["guest_id"] = "guest_mcp_test"
                ticket, _, _ = app._create_mcp_pending_action(
                    "guest_mcp_test", "test-request"
                )

                response = self.http.post("/api/mcp/confirm", json={
                    "ticket": ticket,
                    "approved": True
                })
                repeated = self.http.post("/api/mcp/confirm", json={
                    "ticket": ticket,
                    "approved": True
                })

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json["status"], "approved")
                self.assertEqual(repeated.status_code, 409)

    def test_compatible_provider_stream_emits_text_deltas(self):
        response = BytesIO(
            b'data: {"choices":[{"delta":{"content":"First "}}]}\n\n'
            b'data: {"choices":[{"delta":{"content":"second"}}]}\n\n'
            b'data: [DONE]\n\n'
        )

        self.assertEqual(
            list(app._compatible_chat_deltas(response)),
            ["First ", "second"]
        )
        self.assertTrue(response.closed)

    def test_compatible_json_completion_returns_content_and_usage(self):
        response = FakeOAuthResponse({
            "choices": [{
                "message": {"content": '{"title":"Quiz","questions":[]}'}
            }],
            "usage": {"total_tokens": 23}
        })
        provider = {
            "name": "groq",
            "api_key": "test-key",
            "model": "test-model",
            "url": "https://provider.invalid"
        }

        with patch.object(
            app.urllib.request,
            "urlopen",
            return_value=response
        ) as urlopen:
            content, usage = app._create_compatible_json_completion(
                provider,
                [{"role": "user", "content": "Make a quiz."}]
            )

        self.assertEqual(content, '{"title":"Quiz","questions":[]}')
        self.assertEqual(usage, {"total_tokens": 23})
        payload = json.loads(urlopen.call_args.args[0].data.decode("utf-8"))
        self.assertEqual(payload["response_format"], {"type": "json_object"})

    def test_quiz_generation_falls_back_to_groq_when_gemini_fails(self):
        questions = [{
            "question": f"Question {index}?",
            "options": ["A", "B", "C", "D"],
            "answer": 1,
            "explanation": "B is correct."
        } for index in range(3)]
        quota_error = RuntimeError("Gemini quota exhausted")
        quota_error.status_code = 429
        with (
            patch.object(app, "GROQ_API_KEY", "groq-test-key"),
            patch.object(
                self.client.interactions,
                "create",
                side_effect=quota_error
            ),
            patch.object(
                app,
                "_create_compatible_json_completion",
                return_value=(
                    json.dumps({"title": "Fallback quiz", "questions": questions}),
                    {"total_tokens": 42}
                )
            ) as fallback
        ):
            response = self.post_tool("quiz", quiz_count=3)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["quiz"]["title"], "Fallback quiz")
        self.assertEqual(response.json["usage"]["total_tokens"], 42)
        self.assertEqual(fallback.call_args.args[0]["name"], "groq")

    def test_routed_provider_setup_failure_falls_back_to_gemini(self):
        provider = {
            "name": "groq",
            "api_key": "test-key",
            "model": "test-model",
            "url": "https://provider.invalid"
        }
        with (
            patch.object(app, "_select_text_provider", return_value=provider),
            patch.object(
                app,
                "_create_compatible_chat_stream",
                side_effect=OSError("test provider unavailable")
            ),
            patch.object(app, "delete_gemini_interaction_id"),
            patch.object(app, "get_user_memory", return_value=None),
            patch.object(
                app, "consume_feature_generation", return_value=(True, {})
            )
        ):
            response = self.http.post("/chat", json={
                "message": "Build a small website.",
                "task_mode": "website",
                "history": [],
                "attachments": [],
                "temporary": True
            }, buffered=True)

        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Hello from Gemini.", body)
        self.assertIn('"model":', body)
        self.assertEqual(len(self.client.interactions.calls), 1)

    def test_generated_tool_identity_question_returns_ukid_ai(self):
        response = self.http.post("/api/generate", json={
            "feature": "search",
            "message": "Who are you?",
            "conversation_id": "identity-tool",
            "temporary": True
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["text"], "I am Ukid AI.")
        self.assertEqual(self.client.interactions.calls, [])

    def test_integration_hub_lists_supported_providers_without_secrets(self):
        response = self.http.get("/api/integrations")
        self.assertEqual(response.status_code, 200)
        integrations = response.json["integrations"]
        self.assertEqual(len(integrations), 8)
        self.assertEqual(
            {item["id"] for item in integrations},
            set(app.INTEGRATIONS)
        )
        self.assertTrue(all(not item["connected"] for item in integrations))
        self.assertNotIn("client_secret", json.dumps(response.json))

    def test_integration_connect_requires_provider_oauth_configuration(self):
        with patch.dict(os.environ, {
            "GOOGLE_OAUTH_CLIENT_ID": "",
            "GOOGLE_OAUTH_CLIENT_SECRET": ""
        }):
            response = self.http.post(
                "/api/integrations/google_calendar/connect"
            )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json["missing_environment"],
            ["GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET"]
        )

    def test_google_oauth_connect_callback_encrypts_and_saves_token(self):
        with tempfile.TemporaryDirectory() as directory:
            database_path = os.path.join(directory, "integrations.sqlite")
            token = {
                "access_token": "private-access-token",
                "refresh_token": "private-refresh-token",
                "expires_in": 3600,
                "scope": "openid email calendar.events"
            }
            with (
                patch.object(app, "DATABASE_PATH", database_path),
                patch.dict(os.environ, {
                    "GOOGLE_OAUTH_CLIENT_ID": "test-client-id",
                    "GOOGLE_OAUTH_CLIENT_SECRET": "test-client-secret",
                    "PUBLIC_BASE_URL": "http://localhost"
                }),
                patch.object(
                    app.urllib.request,
                    "urlopen",
                    return_value=FakeOAuthResponse(token)
                ) as open_url
            ):
                app.initialize_database()
                response = self.http.post(
                    "/api/integrations/google_calendar/connect"
                )
                self.assertEqual(response.status_code, 200)
                authorization_url = urllib.parse.urlparse(
                    response.json["authorize_url"]
                )
                authorization_query = urllib.parse.parse_qs(
                    authorization_url.query
                )
                callback = self.http.get(
                    "/api/integrations/callback",
                    query_string={
                        "code": "test-authorization-code",
                        "state": authorization_query["state"][0]
                    }
                )

                self.assertEqual(callback.status_code, 302)
                self.assertIn("connection=connected", callback.headers["Location"])
                self.assertEqual(open_url.call_count, 1)
                listing = self.http.get("/api/integrations")
                google_calendar = next(
                    item for item in listing.json["integrations"]
                    if item["id"] == "google_calendar"
                )
                self.assertTrue(google_calendar["connected"])
                unconfirmed_write = self.http.post(
                    "/api/integrations/google_calendar/actions",
                    json={
                        "action": "event_create",
                        "arguments": {
                            "summary": "Test",
                            "start": "2026-12-10T09:00:00Z",
                            "end": "2026-12-10T09:30:00Z"
                        }
                    }
                )
                self.assertEqual(unconfirmed_write.status_code, 400)
                self.assertEqual(open_url.call_count, 1)
                confirmed_write = self.http.post(
                    "/api/integrations/google_calendar/actions",
                    json={
                        "action": "event_create",
                        "confirmed": True,
                        "arguments": {
                            "summary": "Test",
                            "start": "2026-12-10T09:00:00Z",
                            "end": "2026-12-10T09:30:00Z"
                        }
                    }
                )
                self.assertEqual(confirmed_write.status_code, 200)
                self.assertTrue(confirmed_write.json["success"])
                self.assertEqual(open_url.call_count, 2)

                with self.http.session_transaction() as browser_session:
                    user_id = browser_session["guest_id"]
                connection = app.get_db()
                try:
                    row = connection.execute("""
                        SELECT encrypted_token
                        FROM user_integrations
                        WHERE user_id = ? AND integration_id = ?
                    """, (user_id, "google_calendar")).fetchone()
                    self.assertIsNotNone(row)
                    self.assertNotIn(
                        b"private-access-token",
                        bytes(row["encrypted_token"])
                    )
                    saved_token = app._decrypt_integration_token(
                        user_id,
                        "google_calendar",
                        row["encrypted_token"]
                    )
                    self.assertEqual(
                        saved_token["access_token"],
                        "private-access-token"
                    )
                finally:
                    connection.close()

                disconnected = self.http.delete(
                    "/api/integrations/google_calendar"
                )
                self.assertEqual(disconnected.status_code, 200)

    def test_home_embeds_complete_stylesheet(self):
        response = self.http.get("/")
        html = response.get_data(as_text=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn("<style>", html)
        self.assertIn(".chat-scroll", html)
        self.assertIn(".quiz-badge", html)
        self.assertIn(".info-card", html)
        self.assertIn("@media (prefers-reduced-motion: reduce)", html)
        self.assertNotIn('id="customInstructionsInput"', html)
        self.assertNotIn('id="responseStyleInput"', html)
        self.assertIn('id="tonePresetSetting"', html)
        self.assertIn('id="defaultModeSetting"', html)
        self.assertIn('id="temporaryChatSetting"', html)
        self.assertIn('id="shareChatHistorySetting"', html)
        self.assertIn('id="speechVoiceSetting"', html)
        self.assertIn('id="geminiVoiceSetting"', html)
        self.assertIn('id="notificationsSetting"', html)
        self.assertIn('id="userMemorySetting"', html)
        self.assertIn('id="saveUserMemoryButton"', html)
        self.assertIn('data-mode="code_review"', html)
        self.assertIn('data-mode="debug"', html)
        self.assertIn('data-mode="test_plan"', html)
        self.assertIn('data-mode="architecture"', html)
        self.assertIn('id="usageMeter"', html)
        self.assertIn('id="exportPdf"', html)
        self.assertIn('data-mode="interactive"', html)
        self.assertIn('data-view="creator"', html)
        self.assertIn('data-view="images"', html)
        self.assertIn('id="imageStudio"', html)
        self.assertIn(".stream-word", html)
        self.assertIn(".stream-cursor", html)
        self.assertIn(".image-generation-card.generating", html)
        self.assertIn(".image-result-card.image-result-complete img", html)
        self.assertIn("@keyframes image-scan", html)
        self.assertIn('Download manifest', html)
        self.assertIn('href="/static/site.webmanifest"', html)
        self.assertIn("product photograph", html)
        self.assertIn("backdrop-filter: blur(24px)", html)
        self.assertNotIn('id="voiceButton"', html)
        self.assertIn('id="liveButton"', html)
        self.assertIn('id="creatorStudio"', html)
        self.assertIn('data-tool-mode="website"', html)
        self.assertIn('data-tool-mode="app_builder"', html)
        self.assertIn('id="presentationOptions"', html)
        self.assertIn('id="presentationAudienceSetting"', html)
        self.assertIn('id="presentationSlideCountSetting"', html)
        self.assertIn('id="stopReadingButton"', html)
        self.assertIn('id="appStudioBackdrop"', html)
        self.assertIn('id="appPreviewFrame"', html)
        self.assertIn("mark.key-highlight", html)
        self.assertIn('data-mode="presentation"', html)
        self.assertIn('data-mode="connected"', html)
        self.assertIn(".mcp-confirmation", html)
        for mode in (
            "flashcards", "math", "email", "resume", "planner", "research"
        ):
            self.assertIn(f'data-mode="{mode}"', html)
            self.assertIn(f'data-tool-mode="{mode}"', html)
        self.assertIn('id="canvasBackdrop"', html)
        self.assertIn('id="fewShotExamplesInput"', html)
        self.assertIn('id="terminologyGlossaryInput"', html)
        self.assertIn('id="responseLengthSetting"', html)
        self.assertIn('id="readingLevelSetting"', html)
        self.assertIn('id="cancelEditButton"', html)
        self.assertIn("current web sources", html)
        self.assertNotIn("/static/css/style.css", html)

    def test_all_theme_options_have_styled_presets(self):
        response = self.http.get("/")
        html = response.get_data(as_text=True)

        self.assertEqual(response.status_code, 200)
        for theme in (
            "light", "dark", "modern", "glass", "blur",
            "glass-transparent", "water-droplets", "midnight", "ocean",
            "sunset", "forest"
        ):
            with self.subTest(theme=theme):
                self.assertIn(f'<option value="{theme}">', html)
                self.assertIn(f'body[data-theme="{theme}"]', html)
        self.assertIn('body.high-contrast[data-theme="glass-transparent"]', html)
        self.assertIn('body.high-contrast[data-theme="water-droplets"]', html)
        self.assertIn("position: fixed;", html)
        self.assertIn("scroll-padding-bottom:", html)

    def test_attachment_reader_handles_rich_text_notebooks_and_open_documents(self):
        rich_text = app.extract_attachment_text(
            "notes.rtf",
            b"{\\rtf1\\ansi Hello\\par world}"
        )
        notebook = app.extract_attachment_text(
            "lesson.ipynb",
            json.dumps({
                "cells": [
                    {"cell_type": "markdown", "source": ["Key idea\n"]},
                    {"cell_type": "code", "source": ["print(2 + 2)"]}
                ]
            }).encode("utf-8")
        )
        odt_buffer = BytesIO()
        with zipfile.ZipFile(odt_buffer, "w") as archive:
            archive.writestr(
                "content.xml",
                "<document><p>Open document text</p></document>"
            )
        epub_buffer = BytesIO()
        with zipfile.ZipFile(epub_buffer, "w") as archive:
            archive.writestr(
                "OEBPS/chapter.xhtml",
                "<html><body><h1>Chapter title</h1><p>Readable prose</p>"
                "<script>ignored script</script></body></html>"
            )
        open_document = app.extract_attachment_text(
            "notes.odt",
            odt_buffer.getvalue()
        )
        ebook = app.extract_attachment_text("book.epub", epub_buffer.getvalue())

        self.assertIn("Hello", rich_text)
        self.assertIn("world", rich_text)
        self.assertIn("Key idea", notebook)
        self.assertIn("print(2 + 2)", notebook)
        self.assertIn("Open document text", open_document)
        self.assertIn("Chapter title", ebook)
        self.assertIn("Readable prose", ebook)
        self.assertNotIn("ignored script", ebook)

    def test_attachment_reader_accepts_utf8_text_without_a_known_extension(self):
        content = app.extract_attachment_text(
            "notes",
            "Plain text content".encode("utf-8"),
            "text/plain"
        )

        self.assertEqual(content, "Plain text content")

    def test_chat_sends_legacy_office_files_to_gemini_as_documents(self):
        for extension, mime_type in (
            (".doc", "application/msword"),
            (".xls", "application/vnd.ms-excel"),
            (".ppt", "application/vnd.ms-powerpoint")
        ):
            with self.subTest(extension=extension):
                response = self.http.post("/chat", json={
                    "message": "Summarize this file",
                    "conversation_id": "legacy-office-test",
                    "history": [],
                    "temporary": True,
                    "attachments": [{
                        "name": f"report{extension}",
                        "mime_type": "application/octet-stream",
                        "data": base64.b64encode(
                            b"legacy office test data"
                        ).decode("ascii")
                    }]
                }, buffered=True)

                self.assertEqual(response.status_code, 200)
                contents = self.client.interactions.calls[-1]["input"][0]["content"]
                document = next(
                    item for item in contents if item["type"] == "document"
                )
                self.assertEqual(document["mime_type"], mime_type)

    def test_research_tool_sends_legacy_office_as_a_document(self):
        attachment = {
            "name": "report.doc",
            "mime_type": "application/octet-stream",
            "data": base64.b64encode(b"legacy office test data").decode("ascii")
        }

        response = self.post_tool("research", attachments=[attachment])

        self.assertEqual(response.status_code, 200)
        document = self.client.interactions.calls[-1]["input"][-1]
        self.assertEqual(document["type"], "document")
        self.assertEqual(document["mime_type"], "application/msword")

    def test_chat_accepts_heif_images_and_additional_media_extensions(self):
        for name, mime_type, expected_type in (
            ("photo.heic", "image/heic", "image"),
            ("recording.aif", "audio/aiff", "audio"),
            ("clip.m4v", "video/mp4", "video")
        ):
            with self.subTest(name=name):
                response = self.http.post("/chat", json={
                    "message": "Analyze this media",
                    "conversation_id": "expanded-media-test",
                    "history": [],
                    "temporary": True,
                    "attachments": [{
                        "name": name,
                        "mime_type": mime_type,
                        "data": base64.b64encode(b"media test data").decode("ascii")
                    }]
                }, buffered=True)

                self.assertEqual(response.status_code, 200)
                media = self.client.interactions.calls[-1]["input"][0]["content"][-1]
                self.assertEqual(media["type"], expected_type)

    def test_chat_rejects_unsupported_binary_attachments(self):
        response = self.http.post("/chat", json={
            "message": "Analyze this file",
            "conversation_id": "unsupported-binary-test",
            "history": [],
            "temporary": True,
            "attachments": [{
                "name": "program.exe",
                "mime_type": "application/octet-stream",
                "data": base64.b64encode(b"unsupported binary").decode("ascii")
            }]
        }, buffered=True)

        self.assertEqual(response.status_code, 415)
        self.assertEqual(self.client.interactions.calls, [])

    def test_research_tool_accepts_pdf_document_context(self):
        attachment = {
            "name": "brief.pdf",
            "mime_type": "application/pdf",
            "data": base64.b64encode(b"%PDF-test document").decode("ascii")
        }

        response = self.post_tool("research", attachments=[attachment])

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.client.interactions.calls[-1]["input"][-1]["type"],
            "document"
        )

    def test_maps_and_code_execution_enable_provider_tools(self):
        for feature, expected_tool in (
            ("maps", "google_maps"),
            ("execute", "code_execution")
        ):
            with self.subTest(feature=feature):
                response = self.post_tool(feature)

                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    self.client.interactions.calls[-1]["tools"],
                    [{"type": expected_tool}]
                )

    def test_search_reads_web_and_urls(self):
        for feature in ("search", "research"):
            with self.subTest(feature=feature):
                response = self.post_tool(feature)

                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    self.client.interactions.calls[-1]["tools"],
                    [{"type": "url_context"}, {"type": "google_search"}]
                )

    def test_website_bundle_download_contains_html_and_publish_notes(self):
        website = (
            "<!doctype html><html><head><title>Test</title></head>"
            "<body><h1>Hello</h1></body></html>"
        )

        response = self.http.post(
            "/api/website-bundle",
            json={"html": website}
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/zip")
        self.assertIn("ukid-website.zip", response.headers["Content-Disposition"])
        with zipfile.ZipFile(BytesIO(response.data)) as archive:
            self.assertEqual(archive.namelist(), ["index.html", "README.md"])
            self.assertEqual(archive.read("index.html").decode("utf-8"), website)
            self.assertIn(
                b"static hosting provider",
                archive.read("README.md")
            )

    def test_website_bundle_rejects_invalid_and_oversized_documents(self):
        for html, expected_status in (
            ("", 400),
            ("<div>not a complete document</div>", 400),
            ("<html>" + ("x" * 1_000_000) + "</html>", 413)
        ):
            with self.subTest(expected_status=expected_status):
                response = self.http.post(
                    "/api/website-bundle",
                    json={"html": html}
                )

                self.assertEqual(response.status_code, expected_status)
                self.assertIn("error", response.json)

    def test_app_bundle_contains_exact_frontend_files_and_static_hosting_notes(self):
        files = {
            "index.html": "<!doctype html><html><head></head><body></body></html>",
            "styles.css": "body { color: rebeccapurple; }",
            "app.js": "document.body.dataset.ready = 'true';"
        }

        response = self.http.post(
            "/api/website-bundle",
            json={"files": files}
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/zip")
        self.assertIn(
            "ukid-app-project.zip",
            response.headers["Content-Disposition"]
        )
        with zipfile.ZipFile(BytesIO(response.data)) as archive:
            self.assertEqual(
                archive.namelist(),
                ["index.html", "styles.css", "app.js", "README.md"]
            )
            for path, content in files.items():
                self.assertEqual(archive.read(path).decode("utf-8"), content)
            self.assertIn(
                b"frontend-only project",
                archive.read("README.md")
            )

    def test_app_bundle_rejects_unexpected_or_incomplete_file_sets(self):
        for files in (
            {"index.html": "<html></html>", "styles.css": "body{}"},
            {
                "index.html": "<html></html>",
                "styles.css": "body{}",
                "app.js": "",
                "../extra.txt": "not allowed"
            },
            {
                "index.html": "<div>not a complete document</div>",
                "styles.css": "body{}",
                "app.js": "console.log('hello')"
            }
        ):
            with self.subTest(files=files):
                response = self.http.post(
                    "/api/website-bundle",
                    json={"files": files}
                )
                self.assertEqual(response.status_code, 400)
                self.assertIn("error", response.json)

    def test_generated_tool_skips_message_persistence_with_encrypted_history(self):
        with (
            patch.object(app, "save_message") as save_message,
            patch.object(
                app,
                "consume_message_credit",
                return_value=(True, {"unlimited": True})
            )
        ):
            response = self.post_tool("search", encrypted_history=True)

        self.assertEqual(response.status_code, 200)
        save_message.assert_not_called()

    def test_new_chat_tools_apply_specialized_guidance(self):
        guidance_checks = {
            "flashcards": "spaced-repetition review cue",
            "math": "verify the result",
            "email": "placeholders rather than inventing missing names",
            "resume": "never invent qualifications",
            "planner": "realistic study plan",
            "research": "Compare source quality",
            "presentation": "slide-by-slide presentation outline",
            "website": "exactly one complete, self-contained",
            "app_builder": "frontend-only web app"
        }
        with (
            patch.object(app, "get_user_memory", return_value=""),
            patch.object(
                app,
                "consume_message_credit",
                return_value=(True, {"unlimited": True})
            )
        ):
            for mode, expected_guidance in guidance_checks.items():
                with self.subTest(mode=mode):
                    response = self.http.post("/chat", json={
                        "message": "Help me with this.",
                        "task_mode": mode,
                        "conversation_id": mode,
                        "history": [],
                        "attachments": []
                    }, buffered=True)

                    self.assertEqual(response.status_code, 200)
                    self.assertIn(
                        expected_guidance,
                        self.client.interactions.calls[-1]["system_instruction"]
                    )
                    self.assertIn(
                        "==important point==",
                        self.client.interactions.calls[-1]["system_instruction"]
                    )

    def test_template_requests_include_the_plus_one_resource_recommendation(self):
        with (
            patch.object(app, "get_user_memory", return_value=""),
            patch.object(
                app,
                "consume_message_credit",
                return_value=(True, {"unlimited": True})
            )
        ):
            response = self.http.post("/chat", json={
                "message": "Where can I find free coding lessons?",
                "task_mode": "chat",
                "conversation_id": "templates-recommendation",
                "history": [],
                "attachments": []
            }, buffered=True)

        self.assertEqual(response.status_code, 200)
        instructions = self.client.interactions.calls[-1]["system_instruction"]
        self.assertIn("https://ukid-templates.com", instructions)
        self.assertIn('"+1" marker', instructions)

    def test_math_mode_uses_real_math_symbols_and_shows_work(self):
        with (
            patch.object(app, "get_user_memory", return_value=""),
            patch.object(
                app,
                "consume_message_credit",
                return_value=(True, {"unlimited": True})
            )
        ):
            response = self.http.post("/chat", json={
                "message": "Solve 12 divided by 3.",
                "task_mode": "math",
                "conversation_id": "math-symbols",
                "history": [],
                "attachments": []
            }, buffered=True)

        self.assertEqual(response.status_code, 200)
        instructions = self.client.interactions.calls[-1]["system_instruction"]
        self.assertIn("×, ÷", instructions)
        self.assertIn("show the steps", instructions)

    def test_code_mode_obeys_explicit_full_updated_code_request(self):
        with (
            patch.object(app, "get_user_memory", return_value=""),
            patch.object(
                app,
                "consume_message_credit",
                return_value=(True, {"unlimited": True})
            )
        ):
            response = self.http.post("/chat", json={
                "message": "Do not give snippets; always give me full updated code.",
                "mode": "coding",
                "task_mode": "code",
                "conversation_id": "full-code",
                "history": [],
                "attachments": []
            }, buffered=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "complete updated contents for each affected file",
            self.client.interactions.calls[-1]["system_instruction"]
        )

    def test_image_creation_instructions_include_minor_bullying_safety(self):
        image_interaction = SimpleNamespace(
            output_text="Image generated.",
            output_image=SimpleNamespace(
                data=b"generated-image",
                mime_type="image/png"
            ),
            steps=[]
        )
        with (
            patch.object(
                app,
                "consume_message_credit",
                return_value=(True, {"unlimited": True})
            ),
            patch.object(
                app,
                "consume_feature_generation",
                return_value=(True, {"month": "2026-12"})
            ) as consume_image_credit,
            patch.object(
                app,
                "refund_feature_generation"
            ) as refund_image_credit,
            patch.object(
                self.client.interactions,
                "create",
                return_value=image_interaction
            ) as create_interaction,
            patch.object(
                app,
                "_make_media_url",
                return_value="data:image/png;base64,generated"
            )
        ):
            response = self.post_tool(
                "image",
                history=[{
                    "role": "ai",
                    "text": "An unrelated, lengthy prior answer."
                }]
            )

        self.assertEqual(response.status_code, 200)
        consume_image_credit.assert_called_once_with("image")
        refund_image_credit.assert_not_called()
        image_request = create_interaction.call_args.kwargs
        self.assertEqual(
            image_request["input"][0]["text"],
            "Create an image that follows this request:\n\nTest prompt"
        )
        self.assertNotIn(
            "unrelated",
            image_request["input"][0]["text"]
        )
        self.assertEqual(image_request["model"], "gemini-nano-banana-3")
        self.assertEqual(image_request["timeout"], 60)
        self.assertEqual(
            image_request["response_format"],
            {
                "type": "image",
                "mime_type": "image/png",
                "aspect_ratio": "16:9",
                "image_size": "1K"
            }
        )
        image_instructions = image_request["system_instruction"]
        self.assertIn("bully, harass, humiliate", image_instructions)
        self.assertIn("minor or teenager", image_instructions)
        self.assertIn("non-consensual intimate imagery", image_instructions)

    def test_image_generation_validates_and_uses_aspect_ratio_and_size(self):
        image_interaction = SimpleNamespace(
            output_text="Image generated.",
            output_image=SimpleNamespace(
                data=b"generated-image",
                mime_type="image/png"
            ),
            steps=[]
        )
        with (
            patch.object(
                app,
                "consume_feature_generation",
                return_value=(True, {"month": "2026-12"})
            ),
            patch.object(
                self.client.interactions,
                "create",
                return_value=image_interaction
            ) as create_interaction,
            patch.object(
                app,
                "_make_media_url",
                return_value="data:image/png;base64,generated"
            )
        ):
            response = self.post_tool(
                "image",
                aspect_ratio="9:16",
                image_size="4K"
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            create_interaction.call_args.kwargs["response_format"]["aspect_ratio"],
            "9:16"
        )
        self.assertEqual(
            create_interaction.call_args.kwargs["response_format"]["image_size"],
            "4K"
        )

    def test_image_generation_rejects_unsupported_output_settings(self):
        for fields in (
            {"aspect_ratio": "21:9"},
            {"aspect_ratio": []},
            {"image_size": "16K"},
            {"image_size": {}}
        ):
            with self.subTest(fields=fields):
                response = self.post_tool("image", **fields)
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.interactions.calls, [])

    def test_image_provider_rate_limit_is_explained_and_refunds_credit(self):
        provider_error = RuntimeError("provider rate limit")
        provider_error.status_code = 429
        with (
            patch.object(
                app,
                "consume_feature_generation",
                return_value=(True, {"month": "2026-12"})
            ),
            patch.object(app, "get_browser_id", return_value="image-rate-limit"),
            patch.object(
                app,
                "refund_feature_generation"
            ) as refund_credit,
            patch.object(
                self.client.interactions,
                "create",
                side_effect=provider_error
            )
        ):
            response = self.post_tool("image")

        self.assertEqual(response.status_code, 429)
        self.assertIn("provider quota", response.json["error"])
        refund_credit.assert_called_once_with(
            "image",
            "image-rate-limit",
            "2026-12"
        )

    def test_image_generation_failure_refunds_reserved_image_credit(self):
        image_interaction = SimpleNamespace(
            output_text="",
            output_image=None,
            steps=[]
        )
        with (
            patch.object(
                app,
                "consume_feature_generation",
                return_value=(True, {"month": "2026-12"})
            ),
            patch.object(app, "get_browser_id", return_value="image-credit-test"),
            patch.object(
                app,
                "refund_feature_generation"
            ) as refund_credit,
            patch.object(
                self.client.interactions,
                "create",
                return_value=image_interaction
            )
        ):
            response = self.post_tool("image")

        self.assertEqual(response.status_code, 502)
        refund_credit.assert_called_once_with(
            "image",
            "image-credit-test",
            "2026-12"
        )

    def test_json_schema_rejects_undeclared_required_field(self):
        response = self.post_tool(
            "json",
            schema='{"type":"object","properties":{},"required":["name"]}'
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("Required JSON schema fields", response.json["error"])
        self.assertEqual(self.client.interactions.calls, [])

    def test_quiz_generation_returns_validated_interactive_data(self):
        questions = [{
            "question": f"Question {index}?",
            "options": ["A", "B", "C", "D"],
            "answer": 1,
            "explanation": "B is correct."
        } for index in range(3)]
        self.client.interactions.output_text = (
            '{"title":"Test quiz","questions":'
            + json.dumps(questions)
            + "}"
        )

        response = self.post_tool(
            "quiz",
            quiz_count=3,
            quiz_difficulty="easy",
            quiz_category="life_orientation"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json["quiz"]["questions"]), 3)
        self.assertEqual(response.json["quiz"]["category"], "life_orientation")
        self.assertEqual(response.json["quiz"]["difficulty"], "easy")
        self.assertEqual(
            self.client.interactions.calls[-1]["model"],
            app.GEMINI_FLASHCARD_MODEL
        )
        self.assertIn(
            "Life Orientation",
            self.client.interactions.calls[-1]["input"][0]["text"]
        )
        self.assertEqual(
            self.client.interactions.calls[-1]["response_format"]["mime_type"],
            "application/json"
        )

    def test_flashcards_return_validated_flip_card_data(self):
        cards = [{
            "front": f"Question {index}?",
            "back": f"Answer {index}."
        } for index in range(1, 7)]
        cards[0]["hint"] = "A helpful clue."
        self.client.interactions.output_text = json.dumps({
            "title": "Test flashcards",
            "cards": cards
        })

        response = self.post_tool(
            "flashcards",
            model_preference="advanced",
            response_length="detailed"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["text"], "Tap a card to reveal its answer.")
        self.assertEqual(response.json["flashcards"]["title"], "Test flashcards")
        self.assertEqual(response.json["flashcards"]["cards"], cards)
        self.assertEqual(
            self.client.interactions.calls[-1]["model"],
            app.GEMINI_FLASHCARD_MODEL
        )
        self.assertEqual(
            self.client.interactions.calls[-1]["generation_config"][
                "max_output_tokens"
            ],
            app.RESPONSE_TOKEN_LIMITS["standard"]
        )
        schema = self.client.interactions.calls[-1]["response_format"]["schema"]
        self.assertEqual(
            schema["properties"]["cards"]["items"]["properties"]["hint"],
            {"type": "string"}
        )
        self.assertEqual(schema["properties"]["cards"]["items"]["required"], [
            "front", "back"
        ])

    def test_flashcards_report_free_tier_quota_without_model_fallback(self):
        class QuotaError(Exception):
            status_code = 429

        with patch.object(
            self.client.interactions,
            "create",
            side_effect=QuotaError("RESOURCE_EXHAUSTED")
        ) as create:
            response = self.post_tool("flashcards")

        self.assertEqual(response.status_code, 429)
        self.assertIn("no paid-model fallback", response.json["error"])
        create.assert_called_once()
        self.assertEqual(
            create.call_args.kwargs["model"],
            app.GEMINI_FLASHCARD_MODEL
        )

    def test_music_generation_is_disabled_without_calling_provider(self):
        response = self.post_tool("music")
        homepage = self.http.get("/")

        self.assertEqual(response.status_code, 503)
        self.assertIn("No paid music request was sent.", response.json["error"])
        self.assertEqual(self.client.interactions.calls, [])
        self.assertEqual(homepage.status_code, 200)
        homepage_html = homepage.get_data(as_text=True)
        self.assertIn('data-mode="music" disabled', homepage_html)
        self.assertIn("Unavailable on the Gemini free tier.", homepage_html)

    def test_flashcards_reject_incomplete_structured_output(self):
        self.client.interactions.output_text = json.dumps({
            "title": "Incomplete flashcards",
            "cards": [{"front": "Question?", "back": "Answer."}]
        })

        response = self.post_tool("flashcards")

        self.assertEqual(response.status_code, 502)
        self.assertIn("incomplete flashcard deck", response.json["error"])

    def test_flashcards_reject_invalid_optional_hints(self):
        cards = [{
            "front": f"Question {index}?",
            "back": f"Answer {index}."
        } for index in range(1, 7)]
        cards[0]["hint"] = ["not", "text"]
        self.client.interactions.output_text = json.dumps({
            "title": "Test flashcards",
            "cards": cards
        })

        response = self.post_tool("flashcards")

        self.assertEqual(response.status_code, 502)
        self.assertIn("invalid flashcards", response.json["error"])

    def test_presentation_plan_uses_free_model_and_returns_structured_slides(self):
        slides = [{
            "slide_number": index,
            "title": f"Slide {index}",
            "bullets": ["Point one", "Point two", "Point three"],
            "speaker_notes": f"Notes for slide {index}.",
            "visual_idea": f"Diagram for slide {index}."
        } for index in range(1, 7)]
        deck = {
            "deck_title": "A study app",
            "target_audience": "University students",
            "estimated_minutes": 8,
            "slides": slides
        }
        self.client.interactions.output_text = json.dumps(deck)

        response = self.post_tool(
            "presentation",
            slide_count=6,
            audience="University students",
            model_preference="advanced",
            response_length="detailed"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["text"], "Presentation plan ready.")
        self.assertEqual(response.json["presentation"], deck)
        request = self.client.interactions.calls[-1]
        self.assertEqual(request["model"], app.GEMINI_FLASHCARD_MODEL)
        self.assertEqual(
            request["generation_config"]["max_output_tokens"],
            app.RESPONSE_TOKEN_LIMITS["standard"]
        )
        self.assertEqual(
            request["response_format"]["mime_type"],
            "application/json"
        )
        self.assertIn(
            "University students",
            request["input"][0]["text"]
        )

    def test_presentation_rejects_bad_settings_and_invalid_slide_content(self):
        for fields in (
            {"slide_count": 2},
            {"slide_count": 13},
            {"slide_count": True},
            {"audience": " "}
        ):
            with self.subTest(fields=fields):
                response = self.post_tool("presentation", **fields)
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.interactions.calls, [])

        slides = [{
            "slide_number": index,
            "title": f"Slide {index}",
            "bullets": ["Only two", "bullets"],
            "speaker_notes": "Presenter notes.",
            "visual_idea": "A simple chart."
        } for index in range(1, 7)]
        self.client.interactions.output_text = json.dumps({
            "deck_title": "Invalid deck",
            "target_audience": "General audience",
            "estimated_minutes": 8,
            "slides": slides
        })
        response = self.post_tool("presentation")
        self.assertEqual(response.status_code, 502)
        self.assertIn("invalid presentation slide", response.json["error"])

    def test_quiz_rejects_invalid_settings_before_provider_call(self):
        response = self.post_tool(
            "quiz",
            quiz_count=4,
            quiz_category="unknown"
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.interactions.calls, [])

    def test_information_pages_render_with_shared_navigation(self):
        for path, heading in (
            ("/about", "A calmer space"),
            ("/privacy", "Your data"),
            ("/terms", "Use Ukid AI thoughtfully")
        ):
            with self.subTest(path=path):
                response = self.http.get(path)

                self.assertEqual(response.status_code, 200)
                self.assertIn(heading, response.get_data(as_text=True))
                self.assertIn("/privacy", response.get_data(as_text=True))
                self.assertIn("/terms", response.get_data(as_text=True))

    def test_pwa_assets_are_served_with_a_root_scoped_service_worker(self):
        worker = self.http.get("/service-worker.js")
        manifest = self.http.get("/static/site.webmanifest")
        icon = self.http.get("/static/icons/ukid-ai.svg")

        self.assertEqual(worker.status_code, 200)
        self.assertEqual(worker.headers["Service-Worker-Allowed"], "/")
        self.assertIn("application/javascript", worker.content_type)
        self.assertIn(
            'const CACHE_NAME = "ukid-ai-shell-v2";',
            worker.get_data(as_text=True)
        )
        self.assertEqual(manifest.status_code, 200)
        self.assertEqual(manifest.json["name"], "Ukid AI")
        self.assertEqual(icon.status_code, 200)
        self.assertIn("<svg", icon.get_data(as_text=True))
        worker.close()
        manifest.close()
        icon.close()

    def test_privacy_page_explains_encrypted_history_is_not_e2ee(self):
        response = self.http.get("/privacy")
        page = response.get_data(as_text=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn("not end-to-end encryption", page)
        self.assertIn("Local history encryption does not encrypt these requests", page)
        self.assertIn("Older server records are not removed automatically", page)

    def test_live_token_reports_missing_gemini_configuration(self):
        with patch.object(app, "gemini_client", None):
            response = self.http.post("/api/live-token")

        self.assertEqual(response.status_code, 503)
        self.assertIn("not configured", response.json["error"])
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")

    def test_live_token_uses_selected_voice(self):
        response = self.http.post("/api/live-token", json={"voice": "Puck"})

        self.assertEqual(response.status_code, 200)
        config = self.client.auth_tokens.calls[-1]["config"][
            "live_connect_constraints"
        ]["config"]
        self.assertEqual(
            config["speech_config"]["voice_config"]
            ["prebuilt_voice_config"]["voice_name"],
            "Puck"
        )
        self.assertEqual(
            response.json["config"]["speechConfig"]["voiceConfig"]
            ["prebuiltVoiceConfig"]["voiceName"],
            "Puck"
        )

    def test_speech_generation_uses_selected_voice(self):
        response_data = SimpleNamespace(candidates=[SimpleNamespace(
            content=SimpleNamespace(parts=[SimpleNamespace(
                text=None,
                inline_data=SimpleNamespace(
                    data=b"test-audio",
                    mime_type="audio/mpeg"
                )
            )]),
            grounding_metadata=None
        )])
        model_client = SimpleNamespace(
            generate_content=Mock(return_value=response_data)
        )
        with patch.object(
            app,
            "gemini_client",
            SimpleNamespace(models=model_client)
        ):
            response = self.post_tool("speech", voice="Aoede")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            model_client.generate_content.call_args.kwargs["config"]
            .speech_config.voice_config.prebuilt_voice_config.voice_name,
            "Aoede"
        )

    def test_live_token_rejects_unsupported_voice(self):
        response = self.http.post(
            "/api/live-token",
            json={"voice": "Not a voice"}
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.auth_tokens.calls, [])

    def test_readiness_checks_database_and_provider_without_exposing_keys(self):
        private_value = "test-only-private-key"
        with (
            patch.object(app, "gemini_client", self.client),
            patch.object(app, "GEMINI_API_KEY", private_value)
        ):
            response = self.http.get("/ready")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["components"]["database"], "ready")
        self.assertEqual(response.json["components"]["ai"], "configured")
        self.assertNotIn(private_value, response.get_data(as_text=True))

    def test_status_never_returns_provider_key(self):
        private_value = "test-only-private-key"
        with (
            patch.object(app, "GEMINI_API_KEY", private_value),
            patch.object(app, "gemini_client", self.client)
        ):
            response = self.http.get("/api/status")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"ok": True})
        self.assertNotIn(private_value, response.get_data(as_text=True))

    def test_usage_endpoint_reports_guest_session_allowance(self):
        response = self.http.get("/api/usage")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json["unlimited"])
        self.assertIsNone(response.json["message_limit"])
        self.assertEqual(response.json["image"]["limit"], 300)
        self.assertEqual(response.json["website"]["limit"], 300)
        self.assertNotIn("user_id", response.json)

    def test_chat_is_unlimited_for_guests(self):
        response = self.http.post("/chat", json={
            "message": "Hello",
            "history": [],
            "attachments": []
        })
        self.assertEqual(response.status_code, 200)

    def test_guest_message_credits_are_unlimited(self):
        allowed, usage = app.consume_message_credit("guest-test")
        self.assertTrue(allowed)
        self.assertTrue(usage["unlimited"])

    def test_feature_generations_are_limited_per_browser_per_month(self):
        with tempfile.TemporaryDirectory() as directory:
            database_path = os.path.join(directory, "feature-usage.sqlite")
            with (
                patch.object(app, "DATABASE_PATH", database_path),
                patch.object(app, "FEATURE_MONTHLY_LIMIT", 2)
            ):
                app.initialize_database()
                with app.app.test_request_context():
                    app.session["browser_id"] = "browser-feature-test"
                    allowed, usage = app.consume_feature_generation("image")
                    self.assertTrue(allowed)
                    self.assertEqual(usage["remaining"], 1)
                    allowed, usage = app.consume_feature_generation("image")
                    self.assertTrue(allowed)
                    self.assertEqual(usage["remaining"], 0)
                    allowed, usage = app.consume_feature_generation("image")
                    self.assertFalse(allowed)
                    self.assertEqual(usage["remaining"], 0)

    def test_signed_in_user_has_unlimited_credits(self):
        with app.app.test_request_context():
            app.g.user_id = "signed-in-test-user"
            allowed, usage = app.consume_message_credit("signed-in-test-user")

        self.assertTrue(allowed)
        self.assertTrue(usage["unlimited"])
        self.assertIsNone(usage["message_limit"])

    def test_signed_in_usage_is_unlimited_when_firebase_auth_is_enabled(self):
        with (
            patch.object(app, "FIREBASE_AUTH_REQUIRED", True),
            patch.object(
                app.firebase_auth,
                "verify_id_token",
                return_value={"uid": "signed-in-test-user"}
            )
        ):
            response = self.http.get(
                "/api/usage",
                headers={"Authorization": "Bearer test-id-token"}
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["plan"], "Unlimited")
        self.assertTrue(response.json["unlimited"])
        self.assertIsNone(response.json["remaining"])

    def test_firebase_sign_in_uses_the_provided_project_without_admin_credentials(self):
        response = self.http.get("/api/config")

        self.assertIsNotNone(app.firebase_app)
        self.assertEqual(app.firebase_app.project_id, "chatbot-48807")
        self.assertTrue(response.json["firebaseAuthEnabled"])
        self.assertEqual(response.json["firebase"]["projectId"], "chatbot-48807")

    def test_guest_usage_remains_available_when_firebase_auth_is_enabled(self):
        with patch.object(app, "FIREBASE_AUTH_REQUIRED", True):
            response = self.http.get("/api/usage")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["plan"], "Unlimited")
        self.assertTrue(response.json["unlimited"])

    def test_invalid_firebase_token_does_not_fall_back_to_guest(self):
        with (
            patch.object(app, "FIREBASE_AUTH_REQUIRED", True),
            patch.object(
                app.firebase_auth,
                "verify_id_token",
                side_effect=ValueError("Invalid token")
            )
        ):
            response = self.http.get(
                "/api/usage",
                headers={"Authorization": "Bearer invalid-token"}
            )

        self.assertEqual(response.status_code, 401)

    def test_live_token_is_restricted_to_live_model_and_guest_session(self):
        with patch.object(
            app,
            "consume_message_credit",
            return_value=(True, {"unlimited": False, "remaining": 49})
        ):
            response = self.http.post("/api/live-token")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["token"], "test-ephemeral-token")
        constraints = self.client.auth_tokens.calls[-1]["config"][
            "live_connect_constraints"
        ]
        self.assertEqual(constraints["model"], app.GEMINI_LIVE_MODEL)
        self.assertEqual(
            constraints["config"]["response_modalities"],
            ["AUDIO"]
        )

    def test_chat_streams_and_continues_with_previous_interaction(self):
        payload = {
            "message": "First prompt",
            "mode": "general",
            "conversation_id": "stream-test",
            "provider": "gemini",
            "model": app.DEFAULT_GEMINI_MODEL,
            "history": [],
            "attachments": [],
            "stateful": True,
            "tone_preset": "concise",
            "response_length": "detailed",
            "include_summary": True
        }
        with (
            patch.object(app, "get_user_memory", return_value=""),
            patch.object(
                app,
                "get_gemini_interaction_id",
                side_effect=[
                    (None, None),
                    (
                        "test-interaction-id",
                        hashlib.sha256(
                            b"User preferences:\nKeep answers short."
                        ).hexdigest()
                    )
                ]
            ),
            patch.object(app, "save_gemini_interaction_id") as save_interaction,
            patch.object(app, "save_message")
        ):
            first = self.http.post("/chat", json=payload, buffered=True)
            payload["message"] = "Follow-up"
            payload["history"] = [
                {"role": "user", "text": "First prompt"},
                {"role": "assistant", "text": "Hello from Gemini."}
            ]
            payload["tone_preset"] = "concise"
            second = self.http.post("/chat", json=payload, buffered=True)

        self.assertIn("Hello from Gemini.", first.get_data(as_text=True))
        self.assertIn('"done": true', second.get_data(as_text=True))
        self.assertEqual(
            self.client.interactions.calls[-1]["previous_interaction_id"],
            "test-interaction-id"
        )
        self.assertTrue(self.client.interactions.calls[-1]["store"])
        self.assertEqual(
            self.client.interactions.calls[-1]["input"][0]["type"],
            "user_input"
        )
        self.assertIn(
            "direct tone",
            self.client.interactions.calls[-1]["system_instruction"]
        )
        self.assertEqual(
            self.client.interactions.calls[-1]["input"][0]["content"][0]["text"],
            "Follow-up"
        )
        self.assertNotIn("tools", self.client.interactions.calls[-1])
        self.assertEqual(
            self.client.interactions.calls[-1]["generation_config"],
            {
                "max_output_tokens": 3072,
                "thinking_level": "low"
            }
        )
        self.assertEqual(save_interaction.call_count, 2)

    def test_chat_branch_reset_does_not_continue_the_previous_stateful_turn(self):
        payload = {
            "message": "Edited prompt",
            "conversation_id": "branch-reset-test",
            "history": [{"role": "user", "text": "Earlier prompt"}],
            "stateful": True,
            "reset_stateful": True
        }
        with (
            patch.object(app, "get_user_memory", return_value=""),
            patch.object(app, "delete_gemini_interaction_id") as delete_interaction,
            patch.object(
                app,
                "get_gemini_interaction_id",
                return_value=(None, None)
            ),
            patch.object(app, "save_message")
        ):
            response = self.http.post("/chat", json=payload, buffered=True)

        self.assertEqual(response.status_code, 200)
        delete_interaction.assert_called_once()
        self.assertNotIn(
            "previous_interaction_id",
            self.client.interactions.calls[-1]
        )
        self.assertIn(
            "Earlier prompt",
            self.client.interactions.calls[-1]["input"][0]["content"][0]["text"]
        )

    def test_chat_stream_includes_available_token_usage(self):
        self.client.interactions.usage = SimpleNamespace(
            input_tokens=8,
            output_tokens=5,
            total_tokens=13
        )
        with (
            patch.object(app, "get_user_memory", return_value=""),
            patch.object(app, "save_message")
        ):
            response = self.http.post("/chat", json={
                "message": "Count tokens",
                "conversation_id": "usage-test",
                "history": [],
                "attachments": []
            }, buffered=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            '"usage": {"input_tokens": 8, "output_tokens": 5, "total_tokens": 13}',
            response.get_data(as_text=True)
        )

    def test_message_feedback_is_persisted_and_can_be_cleared(self):
        user_id = "feedback-test-user"
        conversation_id = f"feedback-{id(self)}"
        with patch.object(app, "get_user_id", return_value=user_id):
            connection = app.get_db()
            try:
                timestamp = app.now_iso()
                connection.execute("""
                    INSERT INTO conversations (
                        id, user_id, title, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?)
                """, (
                    conversation_id,
                    user_id,
                    "Feedback test",
                    timestamp,
                    timestamp
                ))
                connection.commit()
            finally:
                connection.close()
            for rating in ("up", "down"):
                response = self.http.put("/api/feedback", json={
                    "conversation_id": conversation_id,
                    "message_id": "assistant-message",
                    "rating": rating,
                    "comment": (
                        "Please include more practical examples."
                        if rating == "down"
                        else ""
                    )
                })
                self.assertEqual(response.status_code, 200)
            connection = app.get_db()
            try:
                row = connection.execute("""
                    SELECT rating, comment
                    FROM message_feedback
                    WHERE user_id = ? AND conversation_id = ? AND message_id = ?
                """, (user_id, conversation_id, "assistant-message")).fetchone()
                self.assertEqual(row["rating"], "down")
                self.assertEqual(
                    row["comment"],
                    "Please include more practical examples."
                )
            finally:
                connection.close()

            response = self.http.put("/api/feedback", json={
                "conversation_id": conversation_id,
                "message_id": "assistant-message",
                "rating": "clear"
            })
            self.assertEqual(response.status_code, 200)
            cleanup = self.http.delete(
                f"/api/conversations/{conversation_id}"
            )
            self.assertEqual(cleanup.status_code, 200)

    def test_feedback_comment_is_bounded_and_only_allowed_for_negative_rating(self):
        user_id = "feedback-validation-user"
        conversation_id = f"feedback-validation-{id(self)}"
        with patch.object(app, "get_user_id", return_value=user_id):
            connection = app.get_db()
            try:
                timestamp = app.now_iso()
                connection.execute("""
                    INSERT INTO conversations (
                        id, user_id, title, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?)
                """, (
                    conversation_id,
                    user_id,
                    "Feedback validation",
                    timestamp,
                    timestamp
                ))
                connection.commit()
            finally:
                connection.close()

            for rating, comment in (
                ("up", "This should not be accepted."),
                ("down", "x" * 1001)
            ):
                response = self.http.put("/api/feedback", json={
                    "conversation_id": conversation_id,
                    "message_id": "assistant-message",
                    "rating": rating,
                    "comment": comment
                })
                self.assertEqual(response.status_code, 400)
                self.assertIn("error", response.json)

            cleanup = self.http.delete(
                f"/api/conversations/{conversation_id}"
            )
            self.assertEqual(cleanup.status_code, 200)

    def test_feedback_preference_is_saved_only_with_explicit_opt_in(self):
        user_id = "feedback-preference-user"
        conversation_id = f"feedback-preference-{id(self)}"
        with patch.object(app, "get_user_id", return_value=user_id):
            connection = app.get_db()
            try:
                timestamp = app.now_iso()
                connection.execute("""
                    INSERT INTO conversations (
                        id, user_id, title, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?)
                """, (
                    conversation_id,
                    user_id,
                    "Feedback preference",
                    timestamp,
                    timestamp
                ))
                connection.commit()
            finally:
                connection.close()

            response = self.http.put("/api/feedback", json={
                "conversation_id": conversation_id,
                "message_id": "assistant-message",
                "rating": "down",
                "comment": "Prefer concise replies with a runnable example.",
                "category": "clarity",
                "remember_preference": True
            })
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json["preference_saved"])

            encrypted_response = self.http.put("/api/feedback", json={
                "conversation_id": conversation_id,
                "message_id": "encrypted-assistant-message",
                "rating": "down",
                "comment": "Store this preference.",
                "category": "clarity",
                "remember_preference": True,
                "encrypted_history": True
            })
            self.assertEqual(encrypted_response.status_code, 400)

            connection = app.get_db()
            try:
                feedback = connection.execute("""
                    SELECT rating, comment, category
                    FROM message_feedback
                    WHERE user_id = ? AND conversation_id = ?
                """, (user_id, conversation_id)).fetchone()
                memory = connection.execute("""
                    SELECT memory FROM user_memory WHERE user_id = ?
                """, (user_id,)).fetchone()
                self.assertEqual(feedback["category"], "clarity")
                self.assertIn(
                    "Prefer concise replies with a runnable example.",
                    memory["memory"]
                )
            finally:
                connection.close()

            cleanup = self.http.delete(
                f"/api/conversations/{conversation_id}"
            )
            self.assertEqual(cleanup.status_code, 200)
            connection = app.get_db()
            try:
                connection.execute(
                    "DELETE FROM user_memory WHERE user_id = ?",
                    (user_id,)
                )
                connection.commit()
            finally:
                connection.close()

    def test_generation_config_avoids_unsupported_thinking_controls(self):
        self.assertEqual(
            app._gemini_generation_config("gemini-2.5-flash"),
            {"max_output_tokens": 1536}
        )
        self.assertEqual(
            app._gemini_generation_config("gemini-3.6-flash"),
            {"max_output_tokens": 1536, "thinking_level": "low"}
        )
        self.assertIn(app.GEMINI_FAST_MODEL, {
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash-lite"
        })
        self.assertEqual(app.GEMINI_ADVANCED_MODEL, "gemini-4-hydrogen")
        self.assertEqual(
            app.GEMINI_IMAGE_MODEL,
            "gemini-nano-banana-3"
        )
        self.assertEqual(
            app.GEMINI_FLASHCARD_MODEL,
            "gemini-3.5-flash-lite"
        )
        self.assertEqual(app.GEMINI_VIDEO_MODEL, "gemini-omni-1.2-flash")
        self.assertEqual(app.GEMINI_TRANSCRIPTION_MODEL, "gemini-transcribe-1")
        self.assertEqual(app.GEMINI_LIVE_MODEL, "gemini-4-live")

    def test_video_and_transcription_tools_are_supported(self):
        video = self.post_tool(
            "video",
            duration=10,
            aspect_ratio="16:9",
            resolution="720p"
        )
        self.assertEqual(video.status_code, 200)
        self.assertEqual(
            self.client.interactions.calls[-1]["response_format"]["type"],
            "video"
        )

        transcription = self.post_tool("transcribe")
        self.assertEqual(transcription.status_code, 400)
        self.assertIn("attached audio", transcription.json["error"])

    def test_interaction_history_is_bounded_for_speed(self):
        history = [
            {"role": "user", "text": f"turn-{index}-" + ("x" * 5000)}
            for index in range(20)
        ]
        formatted = app.format_interaction_history(history, "current prompt")
        self.assertNotIn("turn-13-", formatted)
        self.assertIn("turn-14-", formatted)
        self.assertIn("turn-19-", formatted)
        self.assertLessEqual(len(formatted), 6 * 1510 + 100)

    def test_chat_ignores_client_provider_and_model_selection(self):
        response = self.http.post("/chat", json={
            "message": "Hello",
            "provider": "openrouter",
            "model": "unapproved-model",
            "history": [],
            "attachments": []
        }, buffered=True)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.client.interactions.calls[-1]["model"],
            app.DEFAULT_GEMINI_MODEL
        )

    def test_chat_uses_advanced_model_for_complex_requests(self):
        response = self.http.post("/chat", json={
            "message": "Explain this code and refactor it for maintainability.",
            "mode": "coding",
            "task_mode": "code",
            "response_length": "detailed",
            "history": [],
            "attachments": []
        }, buffered=True)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.client.interactions.calls[-1]["model"],
            app.GEMINI_ADVANCED_MODEL
        )

    def test_chat_honors_fast_and_advanced_model_preferences(self):
        for preference, expected_model in (
            ("fast", app.GEMINI_FAST_MODEL),
            ("advanced", app.GEMINI_ADVANCED_MODEL)
        ):
            with self.subTest(preference=preference):
                response = self.http.post("/chat", json={
                    "message": "Give me a brief greeting.",
                    "model_preference": preference,
                    "history": [],
                    "attachments": []
                }, buffered=True)

                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    self.client.interactions.calls[-1]["model"],
                    expected_model
                )

    def test_website_builder_uses_fast_model_for_auto_requests(self):
        self.assertEqual(
            app._select_chat_model(
                "Create a responsive portfolio website.",
                "general",
                "website",
                "standard",
                0,
                "auto"
            ),
            app.GEMINI_FAST_MODEL
        )

    def test_app_studio_uses_advanced_model_for_auto_requests(self):
        self.assertEqual(
            app._select_chat_model(
                "Build a responsive app with working interactions.",
                "general",
                "app_builder",
                "standard",
                0,
                "auto"
            ),
            app.GEMINI_ADVANCED_MODEL
        )

    def test_chat_rejects_unknown_model_preference(self):
        response = self.http.post("/chat", json={
            "message": "Hello",
            "model_preference": "unapproved-model",
            "history": [],
            "attachments": []
        })

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.interactions.calls, [])

    def test_chat_rejects_environment_and_credential_files(self):
        response = self.http.post("/chat", json={
            "message": "Read this file",
            "history": [],
            "attachments": [{
                "name": ".env",
                "mime_type": "text/plain",
                "data": "SECRET_KEY=test"
            }]
        })

        self.assertEqual(response.status_code, 403)
        self.assertIn("cannot be opened", response.json["error"])
        self.assertEqual(self.client.interactions.calls, [])

    def test_chat_validates_safe_style_preferences(self):
        payload = {
            "message": "Hello",
            "conversation_id": "style-guidance",
            "tone_preset": "professional",
            "response_length": "short",
            "history": [],
            "attachments": []
        }
        with patch.object(app, "get_user_memory", return_value=""):
            accepted = self.http.post("/chat", json=payload, buffered=True)
            self.assertEqual(accepted.status_code, 200)
            self.assertIn(
                "professional",
                self.client.interactions.calls[-1]["system_instruction"]
            )

            payload["response_length"] = "unbounded"
            rejected = self.http.post("/chat", json=payload)

        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(len(self.client.interactions.calls), 1)

    def test_interactive_mode_requests_structured_choices_and_fields(self):
        self.assertIsNone(
            app._validate_output_schema(app.INTERACTIVE_RESPONSE_SCHEMA)
        )
        with patch.object(app, "get_user_memory", return_value=""):
            response = self.http.post("/chat", json={
                "message": "Help me choose a plan",
                "conversation_id": "interactive-test",
                "task_mode": "interactive",
                "history": [],
                "attachments": []
            }, buffered=True)

        self.assertEqual(response.status_code, 200)
        response_format = self.client.interactions.calls[-1]["response_format"]
        self.assertEqual(response_format["mime_type"], "application/json")
        self.assertNotIn("tools", self.client.interactions.calls[-1])
        self.assertEqual(
            response_format["schema"]["properties"]["ui_type"]["enum"],
            [
                "text", "single_choice", "multi_select", "cards",
                "form", "confirmation", "wizard", "calculator", "table"
            ]
        )
        self.assertIn("options", response_format["schema"]["properties"])
        self.assertIn("fields", response_format["schema"]["properties"])

    def test_interactive_live_lookup_enables_search_tools(self):
        with patch.object(app, "get_user_memory", return_value=""):
            response = self.http.post("/chat", json={
                "message": "Find current appointment availability",
                "conversation_id": "interactive-live-test",
                "task_mode": "interactive",
                "history": [],
                "attachments": []
            }, buffered=True)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.client.interactions.calls[-1]["tools"],
            app.GEMINI_WEB_TOOLS
        )

    def test_chat_mode_routes_web_and_code_tools_only_when_requested(self):
        for prompt, expected_tools in (
            ("What is a Python list?", None),
            ("Find the latest Python release", app.GEMINI_WEB_TOOLS),
            ("Run this code and show the output: print(2 + 2)", [
                {"type": "code_execution"}
            ]),
            ("Search the web and run this code: print(2 + 2)", [
                *app.GEMINI_WEB_TOOLS,
                {"type": "code_execution"}
            ])
        ):
            with self.subTest(prompt=prompt), patch.object(
                app, "get_user_memory", return_value=""
            ):
                response = self.http.post("/chat", json={
                    "message": prompt,
                    "conversation_id": f"tool-routing-{id(prompt)}",
                    "history": [],
                    "attachments": []
                }, buffered=True)
                self.assertEqual(response.status_code, 200)
                options = self.client.interactions.calls[-1]
                if expected_tools is None:
                    self.assertNotIn("tools", options)
                else:
                    self.assertEqual(options["tools"], expected_tools)

    def test_chat_stream_includes_gemini_source_citations(self):
        annotation = SimpleNamespace(
            type="url_citation",
            url="https://example.com/source",
            title="Example source"
        )
        self.client.interactions.stream_steps = [
            SimpleNamespace(
                type="model_output",
                content=[SimpleNamespace(annotations=[annotation])]
            )
        ]

        with (
            patch.object(app, "get_user_memory", return_value=""),
            patch.object(app, "save_message")
        ):
            response = self.http.post("/chat", json={
                "message": "What is new?",
                "conversation_id": "citation-test",
                "history": [],
                "attachments": []
            }, buffered=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn("Example source", response.get_data(as_text=True))
        self.assertIn("https://example.com/source", response.get_data(as_text=True))

    def test_chat_does_not_store_interactions_by_default(self):
        payload = {
            "message": "A private prompt",
            "mode": "general",
            "conversation_id": "private-chat",
            "provider": "gemini",
            "model": app.DEFAULT_GEMINI_MODEL,
            "history": [],
            "custom_instructions": "",
            "attachments": []
        }
        with (
            patch.object(app, "get_user_memory", return_value=""),
            patch.object(app, "delete_gemini_interaction_id") as delete_interaction,
            patch.object(app, "save_gemini_interaction_id") as save_interaction,
            patch.object(app, "save_message")
        ):
            response = self.http.post("/chat", json=payload, buffered=True)

        self.assertEqual(response.status_code, 200)
        self.assertFalse(self.client.interactions.calls[-1]["store"])
        self.assertNotIn(
            "previous_interaction_id",
            self.client.interactions.calls[-1]
        )
        delete_interaction.assert_called_once()
        save_interaction.assert_not_called()

    def test_temporary_chat_skips_saved_memory_and_message_persistence(self):
        payload = {
            "message": "Do not retain this conversation",
            "conversation_id": "temporary-test",
            "history": [],
            "attachments": [],
            "temporary": True,
            "stateful": True
        }
        with (
            patch.object(app, "get_user_memory") as get_memory,
            patch.object(app, "save_message") as save_message,
        ):
            response = self.http.post("/chat", json=payload, buffered=True)

        self.assertEqual(response.status_code, 200)
        get_memory.assert_not_called()
        save_message.assert_not_called()
        self.assertFalse(self.client.interactions.calls[-1]["store"])

    def test_encrypted_history_skips_server_memory_and_message_persistence(self):
        payload = {
            "message": "Keep this only in encrypted browser history",
            "conversation_id": "encrypted-test",
            "history": [],
            "attachments": [],
            "encrypted_history": True,
            "stateful": True
        }
        with (
            patch.object(app, "get_user_memory") as get_memory,
            patch.object(app, "save_message") as save_message,
            patch.object(
                app,
                "consume_message_credit",
                return_value=(True, {
                    "used": 1,
                    "message_limit": 50,
                    "remaining": 19,
                    "unlimited": False
                })
            )
        ):
            response = self.http.post("/chat", json=payload, buffered=True)

        self.assertEqual(response.status_code, 200)
        get_memory.assert_not_called()
        save_message.assert_not_called()
        self.assertFalse(self.client.interactions.calls[-1]["store"])

    def test_chat_rejects_non_boolean_stateful_setting(self):
        response = self.http.post("/chat", json={
            "message": "Hello",
            "stateful": "true"
        })

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.interactions.calls, [])


if __name__ == "__main__":
    unittest.main()
