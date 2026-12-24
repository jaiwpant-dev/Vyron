"""Alpha 0.3 brain tests. Providers are mocked: no network, no real keys."""

from __future__ import annotations

import json
import os
import unittest
from unittest import mock

from vyron.brain.planner import BrainPlanner
from vyron.brain.providers import (
    USER_AGENT,
    GeminiProvider,
    GroqProvider,
    ProviderError,
)
from vyron.config.dotenv import load_dotenv
from vyron.config.secrets import get_secret
from vyron.core.engine import VyronEngine
from vyron.core.models import TaskStatus
from vyron.core.planner import Plan, Refusal
from vyron.main import build_providers
from vyron.config.settings import Settings
from vyron.tools.app_launcher import LaunchOutcome
from vyron.tools.builtin import build_default_registry


class FakeAdapter:
    def __init__(self) -> None:
        self.launched: list[str] = []

    def launch(self, app_id: str) -> LaunchOutcome:
        self.launched.append(app_id)
        return LaunchOutcome(True, f"Started {app_id}.", pid=123)

    def is_running(self, app_id, pid):
        return True


class FakeProvider:
    def __init__(self, name, reply=None, error=None):
        self.name = name
        self.model = f"{name.lower()}-test-model"
        self.reply = reply
        self.error = error
        self.calls: list[tuple[str, str]] = []

    def complete(self, system_prompt, user_prompt):
        self.calls.append((system_prompt, user_prompt))
        if self.error is not None:
            raise self.error
        return self.reply


def plan_json(steps, reply="", refusal=""):
    return json.dumps({"steps": steps, "reply": reply, "refusal": refusal})


MULTI_STEP = plan_json(
    [
        {"tool": "open_app", "arguments": {"app_id": "calculator"},
         "description": "Open Calculator"},
        {"tool": "status", "arguments": {}, "description": "Report status"},
    ],
    reply="Calculator khol raha hoon, phir status bata raha hoon.",
)


class BrainPlannerTests(unittest.TestCase):
    def setUp(self):
        self.adapter = FakeAdapter()
        self.registry = build_default_registry(app_adapter=self.adapter)

    def make_engine(self, providers):
        planner = BrainPlanner(self.registry, providers)
        engine = VyronEngine(
            self.registry, planner=planner, brain_status=planner.status_text
        )
        self.addCleanup(engine.shutdown)
        return engine

    def test_deterministic_command_makes_zero_provider_calls(self):
        provider = FakeProvider("Gemini", reply=MULTI_STEP)
        engine = self.make_engine([provider])
        task = engine.wait_for_task(engine.submit("calculator kholo").id)
        self.assertEqual(task.status, TaskStatus.COMPLETED)
        self.assertEqual(provider.calls, [])
        self.assertEqual(self.adapter.launched, ["calculator"])

    def test_free_form_multi_step_plan_executes(self):
        provider = FakeProvider("Gemini", reply=MULTI_STEP)
        engine = self.make_engine([provider])
        task = engine.wait_for_task(
            engine.submit("bhai calculator khol de aur status bhi bata").id
        )
        self.assertEqual(task.status, TaskStatus.COMPLETED)
        self.assertEqual(
            [s.tool_name for s in task.plan_steps], ["open_app", "status"]
        )
        self.assertEqual(self.adapter.launched, ["calculator"])
        self.assertIn("Calculator khol raha hoon", task.result_summary)
        # Only command text + tool schemas were sent.
        system_prompt, user_prompt = provider.calls[0]
        self.assertIn("open_app", system_prompt)
        self.assertEqual(
            user_prompt, "bhai calculator khol de aur status bhi bata"
        )

    def test_writing_request_can_open_notepad(self):
        provider = FakeProvider(
            "Gemini",
            reply=plan_json([
                {"tool": "open_app", "arguments": {"app_id": "notepad"},
                 "description": "Open Notepad"}
            ]),
        )
        engine = self.make_engine([provider])
        task = engine.wait_for_task(engine.submit("mujhe kuch likhna hai").id)
        self.assertEqual(task.status, TaskStatus.COMPLETED)
        self.assertEqual(self.adapter.launched, ["notepad"])

    def test_unsupported_request_refused_honestly(self):
        provider = FakeProvider(
            "Gemini",
            reply=plan_json(
                [], refusal="I cannot open Spotify yet. I can open "
                            "Calculator, Chrome and other listed apps."
            ),
        )
        engine = self.make_engine([provider])
        task = engine.wait_for_task(engine.submit("spotify kholo").id)
        self.assertEqual(task.status, TaskStatus.FAILED)
        self.assertIn("cannot open Spotify", task.result_summary)
        self.assertEqual(self.adapter.launched, [])

    def test_invalid_tool_executes_nothing(self):
        provider = FakeProvider(
            "Gemini",
            reply=plan_json([
                {"tool": "run_shell", "arguments": {"command": "calc"},
                 "description": "shell"}
            ]),
        )
        planner = BrainPlanner(self.registry, [provider])
        result = planner.plan("kuch bhi karo")
        self.assertIsInstance(result, Refusal)
        self.assertEqual(self.adapter.launched, [])

    def test_invalid_arguments_execute_nothing(self):
        for arguments in ({"app_id": "spotify"}, {"app_id": 42}, {}, {"x": 1}):
            provider = FakeProvider(
                "Gemini",
                reply=plan_json([
                    {"tool": "open_app", "arguments": arguments,
                     "description": "Open app"}
                ]),
            )
            planner = BrainPlanner(self.registry, [provider])
            result = planner.plan("app kholo")
            self.assertIsInstance(result, Refusal, arguments)
        self.assertEqual(self.adapter.launched, [])

    def test_no_key_path_is_honest_and_builtin_still_works(self):
        engine = self.make_engine([])
        task = engine.wait_for_task(engine.submit("mujhe kuch likhna hai").id)
        self.assertEqual(task.status, TaskStatus.FAILED)
        self.assertIn("brain is not configured", task.result_summary)
        task = engine.wait_for_task(engine.submit("help").id)
        self.assertEqual(task.status, TaskStatus.COMPLETED)
        self.assertIn("chrome kholo", task.result_summary)

    def test_primary_quota_falls_back_to_secondary(self):
        primary = FakeProvider(
            "Gemini", error=ProviderError("Gemini", "quota", "HTTP 429")
        )
        fallback = FakeProvider("Groq", reply=MULTI_STEP)
        engine = self.make_engine([primary, fallback])
        task = engine.wait_for_task(
            engine.submit("calculator khol de aur status bhi bata").id
        )
        self.assertEqual(task.status, TaskStatus.COMPLETED)
        self.assertEqual(len(primary.calls), 1)
        self.assertEqual(len(fallback.calls), 1)

    def test_all_providers_fail_honestly_without_crash(self):
        providers = [
            FakeProvider("Gemini", error=ProviderError("Gemini", "quota")),
            FakeProvider("Groq", error=ProviderError("Groq", "network")),
        ]
        engine = self.make_engine(providers)
        task = engine.wait_for_task(engine.submit("kuch likhna hai").id)
        self.assertEqual(task.status, TaskStatus.FAILED)
        self.assertIn("quota", task.result_summary)
        self.assertIn("Nothing was executed", task.result_summary)
        self.assertEqual(self.adapter.launched, [])

    def test_unreadable_reply_tries_fallback(self):
        primary = FakeProvider("Gemini", reply="not json at all")
        fallback = FakeProvider("Groq", reply=MULTI_STEP)
        planner = BrainPlanner(self.registry, [primary, fallback])
        result = planner.plan("calculator aur status")
        self.assertIsInstance(result, Plan)
        self.assertEqual(len(result.steps), 2)

    def test_status_reports_brain_without_secrets(self):
        secret = "test-secret-value-12345"
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": secret}):
            providers = build_providers(Settings())
        self.assertEqual([p.name for p in providers], ["Gemini"])
        planner = BrainPlanner(self.registry, providers)
        status = planner.status_text()
        self.assertIn("Gemini", status)
        self.assertNotIn(secret, status)

    def test_placeholder_key_counts_as_not_configured(self):
        with mock.patch.dict(
            os.environ, {"GEMINI_API_KEY": "your-gemini-api-key-here"}
        ):
            self.assertIsNone(get_secret("GEMINI_API_KEY"))
            self.assertEqual(build_providers(Settings()), [])


class ProviderAdapterTests(unittest.TestCase):
    def test_gemini_request_shape_and_no_key_in_error(self):
        seen = {}

        def transport(url, headers, payload, timeout):
            seen["url"] = url
            seen["headers"] = headers
            seen["body"] = json.loads(payload)
            return json.dumps(
                {"candidates": [{"content": {"parts": [
                    {"text": '{"steps":'}, {"text": " []}"}]},
                    "finishReason": "STOP"}]}
            ).encode()

        provider = GeminiProvider(
            "secret-key", "gemini-test", transport=transport
        )
        # Multi-part text is concatenated.
        self.assertEqual(provider.complete("sys", "user"), '{"steps": []}')
        self.assertEqual(
            seen["url"],
            "https://generativelanguage.googleapis.com/v1beta/models/"
            "gemini-test:generateContent",
        )
        # Native endpoint: x-goog-api-key only, never Bearer.
        self.assertEqual(seen["headers"]["x-goog-api-key"], "secret-key")
        self.assertNotIn("Authorization", seen["headers"])
        self.assertEqual(seen["headers"]["User-Agent"], USER_AGENT)
        self.assertEqual(seen["headers"]["Accept"], "application/json")
        self.assertEqual(
            seen["body"]["systemInstruction"], {"parts": [{"text": "sys"}]}
        )
        self.assertEqual(
            seen["body"]["contents"],
            [{"role": "user", "parts": [{"text": "user"}]}],
        )
        self.assertEqual(
            seen["body"]["generationConfig"],
            {"temperature": 0, "responseMimeType": "application/json"},
        )

    def test_gemini_aq_and_aiza_keys_and_groq_bearer(self):
        seen = {}

        def transport(url, headers, payload, timeout):
            seen["url"] = url
            seen["headers"] = headers
            if "generativelanguage" in url:
                return json.dumps(
                    {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}
                ).encode()
            return json.dumps(
                {"choices": [{"message": {"content": "ok"}}]}
            ).encode()

        for key in ("AQ." + "x" * 50, "AIza" + "y" * 35):
            GeminiProvider(key, "m", transport=transport).complete("s", "u")
            self.assertTrue(seen["url"].endswith("/models/m:generateContent"))
            self.assertEqual(seen["headers"]["x-goog-api-key"], key)
            self.assertNotIn("Authorization", seen["headers"])

        GroqProvider("gsk_secret", "m", transport=transport).complete("s", "u")
        self.assertTrue(seen["url"].endswith("/chat/completions"))
        self.assertEqual(seen["headers"]["Authorization"], "Bearer gsk_secret")
        self.assertNotIn("x-goog-api-key", seen["headers"])
        # Cloudflare 1010 fix: real app User-Agent, never Python-urllib.
        self.assertEqual(seen["headers"]["User-Agent"], USER_AGENT)
        self.assertNotIn("Python-urllib", seen["headers"]["User-Agent"])
        self.assertEqual(seen["headers"]["Accept"], "application/json")

    def test_gemini_blocked_and_empty_are_bad_response(self):
        def blocked(url, headers, payload, timeout):
            return json.dumps(
                {"promptFeedback": {"blockReason": "SAFETY"}}
            ).encode()

        with self.assertRaises(ProviderError) as ctx:
            GeminiProvider("k", "m", transport=blocked).complete("s", "u")
        self.assertEqual(ctx.exception.kind, "bad_response")
        self.assertIn("SAFETY", ctx.exception.detail)

        def empty(url, headers, payload, timeout):
            return json.dumps(
                {"candidates": [{"content": {"parts": []},
                                  "finishReason": "MAX_TOKENS"}]}
            ).encode()

        with self.assertRaises(ProviderError) as ctx:
            GeminiProvider("k", "m", transport=empty).complete("s", "u")
        self.assertEqual(ctx.exception.kind, "bad_response")
        self.assertIn("MAX_TOKENS", ctx.exception.detail)

    def test_list_shaped_gemini_error_message_extracted(self):
        import io
        import urllib.error

        body = json.dumps(
            [{"error": {"code": 400, "message": "Invalid Auth key.",
                        "status": "INVALID_ARGUMENT"}}]
        ).encode()

        def transport(url, headers, payload, timeout):
            raise urllib.error.HTTPError(
                url, 400, "Bad Request", None, io.BytesIO(body)
            )

        provider = GeminiProvider("AQ.secret", "m", transport=transport)
        with self.assertRaises(ProviderError) as ctx:
            provider.complete("sys", "user")
        self.assertIn("Invalid Auth key.", ctx.exception.detail)
        self.assertNotIn("AQ.secret", str(ctx.exception))

    def test_http_429_maps_to_quota_without_leaking_key(self):
        import urllib.error

        def transport(url, headers, payload, timeout):
            raise urllib.error.HTTPError(url, 429, "Too Many", None, None)

        provider = GroqProvider("secret-key", "m", transport=transport)
        with self.assertRaises(ProviderError) as ctx:
            provider.complete("sys", "user")
        self.assertEqual(ctx.exception.kind, "quota")
        self.assertNotIn("secret-key", str(ctx.exception))


class DotenvTests(unittest.TestCase):
    def test_load_dotenv_parses_and_never_overrides(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                "# comment\nGEMINI_API_KEY=from-file\n"
                'export GROQ_API_KEY="quoted"\nVYRON_HISTORY=0\n',
                encoding="utf-8",
            )
            with mock.patch.dict(
                os.environ, {"GEMINI_API_KEY": "already-set"}, clear=False
            ):
                os.environ.pop("GROQ_API_KEY", None)
                loaded = load_dotenv([env_file])
                self.assertEqual(loaded, [env_file])
                self.assertEqual(os.environ["GEMINI_API_KEY"], "already-set")
                self.assertEqual(os.environ["GROQ_API_KEY"], "quoted")
                del os.environ["GROQ_API_KEY"]


if __name__ == "__main__":
    unittest.main()
