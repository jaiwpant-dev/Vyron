"""Alpha 0.10.1 crash-proofing regression tests.

Every failure mode here must degrade to an honest message with the
app (or the setup helper) still alive: unexpected provider errors,
a corrupt history database, non-finite settings values, a broken
voice availability check or auto-stop timer, an unwritable .env,
malformed .env content, a missing Playwright package, provider
401/network errors, and a tool that raises on the worker thread.
No real keys, microphone, browser, or network are used.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock


class ExplodingProvider:
    name = "Exploding"
    model = "fake-model"

    def complete(self, system_prompt, user_prompt):
        raise RuntimeError("internal detail that must not leak")


class NonStringProvider:
    name = "NonString"
    model = "fake-model"

    def complete(self, system_prompt, user_prompt):
        return None  # type: ignore[return-value]


class GoodProvider:
    name = "Good"
    model = "fake-model"

    def complete(self, system_prompt, user_prompt):
        return json.dumps(
            {
                "steps": [
                    {
                        "tool": "status",
                        "arguments": {},
                        "description": "Report status",
                    }
                ],
                "reply": "",
                "refusal": "",
            }
        )


class BrainCrashProofingTests(unittest.TestCase):
    def _planner(self, providers):
        from vyron.brain.planner import BrainPlanner
        from vyron.tools.builtin import build_default_registry

        return BrainPlanner(build_default_registry(), providers)

    def test_unexpected_provider_error_falls_back(self):
        from vyron.core.planner import Plan

        planner = self._planner([ExplodingProvider(), GoodProvider()])
        result = planner.plan("kuch free form request batao")
        self.assertIsInstance(result, Plan)
        self.assertEqual(len(result.steps), 1)

    def test_all_providers_exploding_is_honest_refusal(self):
        from vyron.core.planner import Refusal

        planner = self._planner([ExplodingProvider()])
        result = planner.plan("kuch free form request batao")
        self.assertIsInstance(result, Refusal)
        self.assertIn("unexpected provider error", result.reason)
        self.assertIn("Nothing was executed", result.reason)
        self.assertNotIn("internal detail", result.reason)

    def test_non_string_provider_reply_is_unreadable_not_crash(self):
        from vyron.core.planner import Plan, Refusal

        planner = self._planner([NonStringProvider(), GoodProvider()])
        self.assertIsInstance(
            planner.plan("kuch free form request batao"), Plan
        )
        planner = self._planner([NonStringProvider()])
        self.assertIsInstance(
            planner.plan("kuch free form request batao"), Refusal
        )

    def test_http_401_and_network_map_to_honest_kinds(self):
        from vyron.brain.providers import (
            GeminiProvider,
            GroqProvider,
            ProviderError,
        )

        def http_401(url, headers, payload, timeout):
            raise urllib.error.HTTPError(url, 401, "Unauthorized", None, None)

        def no_network(url, headers, payload, timeout):
            raise urllib.error.URLError("name resolution failed")

        for provider in (
            GeminiProvider("fake-key", "fake-model", transport=http_401),
            GroqProvider("fake-key", "fake-model", transport=http_401),
        ):
            with self.assertRaises(ProviderError) as caught:
                provider.complete("system", "user")
            self.assertEqual(caught.exception.kind, "auth")
            self.assertEqual(caught.exception.status, 401)
            self.assertNotIn("fake-key", str(caught.exception))

        provider = GroqProvider(
            "fake-key", "fake-model", transport=no_network
        )
        with self.assertRaises(ProviderError) as caught:
            provider.complete("system", "user")
        self.assertEqual(caught.exception.kind, "network")


class StartupCrashProofingTests(unittest.TestCase):
    def test_corrupt_history_database_still_builds_engine(self):
        from vyron.config.settings import Settings
        from vyron.core.models import TaskStatus
        from vyron.main import build_engine

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            (data_dir / "vyron.db").write_bytes(
                b"this is not a sqlite database" * 50
            )
            engine = build_engine(Settings(data_dir=data_dir))
            try:
                task = engine.submit("status")
                finished = engine.wait_for_task(task.id, timeout=10)
                self.assertIs(finished.status, TaskStatus.COMPLETED)
                self.assertIn("VYRON", finished.result_summary)
            finally:
                engine.shutdown()

    def test_unwritable_data_dir_still_builds_engine(self):
        from vyron.config.settings import Settings
        from vyron.main import build_engine

        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / "blocker"
            blocker.write_text("a file, not a folder")
            engine = build_engine(Settings(data_dir=blocker / "data"))
            try:
                self.assertIn("VYRON", engine.status_summary())
            finally:
                engine.shutdown()

    def test_non_finite_settings_values_are_sanitised(self):
        from vyron.config.settings import Settings

        env = {
            "VYRON_BRAIN_TIMEOUT_SECONDS": "inf",
            "VYRON_VOICE_MAX_SECONDS": "nan",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            settings = Settings.from_env(load_env_file=False)
        self.assertEqual(settings.brain_timeout_seconds, 20.0)
        self.assertEqual(settings.voice_max_seconds, 30.0)

    def test_malformed_env_files_never_crash_loader(self):
        from vyron.config.dotenv import load_dotenv, read_env_file

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            binary = root / ".env"
            binary.write_bytes(bytes(range(256)) * 20)
            environ: dict[str, str] = {}
            loaded = load_dotenv([binary], environ=environ)
            self.assertEqual(loaded, [binary])
            # A directory where .env should be is unreadable, not fatal.
            directory = root / "dir.env"
            directory.mkdir()
            self.assertIsNone(read_env_file(directory))
            self.assertEqual(
                load_dotenv([directory], environ={}), []
            )


class VoiceCrashProofingTests(unittest.TestCase):
    def _controller(self, recorder, stt, **kwargs):
        from vyron.voice.controller import VoiceController

        controller = VoiceController(recorder, stt, **kwargs)
        errors: list[str] = []
        controller.on_error = errors.append
        return controller, errors

    def test_broken_availability_check_degrades_honestly(self):
        from vyron.voice.controller import VoiceState

        class Recorder:
            started = False

            def start(self):
                self.started = True

            def stop(self):
                return b""

        class BrokenSTT:
            def available(self):
                raise RuntimeError("availability boom")

            def transcribe(self, audio_wav):
                return "status"

        recorder = Recorder()
        controller, errors = self._controller(recorder, BrokenSTT())
        self.assertFalse(controller.toggle())
        self.assertIs(controller.state, VoiceState.IDLE)
        self.assertFalse(recorder.started)  # microphone never opened
        self.assertEqual(len(errors), 1)
        self.assertIn("Groq API key", errors[0])

    def test_broken_auto_stop_timer_stops_recording(self):
        from vyron.voice.controller import VoiceState

        class Recorder:
            stopped = 0

            def start(self):
                pass

            def stop(self):
                self.stopped += 1
                return b""

        class STT:
            def available(self):
                return True

            def transcribe(self, audio_wav):
                return "status"

        def broken_timer(interval, function):
            raise RuntimeError("timer boom")

        recorder = Recorder()
        controller, errors = self._controller(
            recorder, STT(), timer_factory=broken_timer
        )
        self.assertFalse(controller.toggle())
        self.assertIs(controller.state, VoiceState.IDLE)
        self.assertEqual(recorder.stopped, 1)  # mic not left open
        self.assertEqual(len(errors), 1)
        self.assertIn("Typed commands still work", errors[0])


class SetupBrainCrashProofingTests(unittest.TestCase):
    def test_unwritable_env_location_is_honest_not_traceback(self):
        from vyron.setup_brain import main

        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / "blocker"
            blocker.write_text("a file, not a folder")
            lines: list[str] = []
            code = main(
                [],
                prompt_fn=lambda: "AIza" + "A" * 35,
                root=blocker,
                out=lines.append,
            )
        self.assertEqual(code, 2)
        self.assertTrue(any("Could not write" in line for line in lines))


class BrowserCrashProofingTests(unittest.TestCase):
    def test_missing_playwright_gives_install_hint(self):
        from vyron.tools.browser_control import (
            BrowserControlError,
            BrowserSession,
        )

        session = BrowserSession(profile=Path(tempfile.gettempdir()))
        # Simulate the package being absent, on any machine.
        with mock.patch.dict(
            sys.modules, {"playwright": None, "playwright.sync_api": None}
        ):
            with self.assertRaises(BrowserControlError) as caught:
                session.play_youtube("lofi music")
        self.assertIn(
            "pip install -r requirements.txt", str(caught.exception)
        )
        session.close()


class WorkerCrashProofingTests(unittest.TestCase):
    def test_tool_exception_fails_task_and_engine_stays_alive(self):
        from vyron.core.engine import VyronEngine
        from vyron.core.models import (
            RiskTier,
            TaskStatus,
            ToolResult,
            ToolSpec,
            VerificationStatus,
        )
        from vyron.tools.builtin import build_default_registry

        registry = build_default_registry()

        def exploding(arguments, token):
            raise RuntimeError("tool boom")

        registry.register(
            ToolSpec(
                name="exploding",
                description="Always raises (test only).",
                risk_tier=RiskTier.READ_ONLY,
            ),
            exploding,
        )

        from vyron.core.models import PlanStep
        from vyron.core.planner import Plan

        class Planner:
            def plan(self, request):
                if request == "explode":
                    return Plan(
                        intent="test",
                        language="en",
                        steps=[
                            PlanStep(
                                description="Explode",
                                tool_name="exploding",
                                arguments={},
                                risk_tier=RiskTier.READ_ONLY,
                            )
                        ],
                    )
                from vyron.core.planner import DeterministicPlanner

                return DeterministicPlanner(registry).plan(request)

        engine = VyronEngine(registry, planner=Planner())
        try:
            failed = engine.wait_for_task(
                engine.submit("explode").id, timeout=10
            )
            self.assertIs(failed.status, TaskStatus.FAILED)
            self.assertIn("tool boom", failed.result_summary)
            # The worker survived: the next command still runs.
            done = engine.wait_for_task(
                engine.submit("status").id, timeout=10
            )
            self.assertIs(done.status, TaskStatus.COMPLETED)
            self.assertIs(
                done.verification_result, VerificationStatus.VERIFIED
            )
            self.assertIsInstance(ToolResult.ok("x"), ToolResult)
        finally:
            engine.shutdown()



class HelpCompletenessTests(unittest.TestCase):
    """In-app help must list the same commands as the README."""

    def test_help_lists_every_command_group(self):
        from vyron.tools.builtin import HELP_TEXT

        for phrase in (
            "help", "status",
            # apps
            "Calculator", "Notepad", "Chrome", "Edge", "VS Code",
            "File Explorer", "Settings", "Paint", "Task Manager",
            # folders
            "Downloads", "Documents", "Desktop", "Pictures", "Music",
            "Videos", "Home",
            # websites
            "YouTube", "Google", "Gmail", "GitHub", "ChatGPT",
            "WhatsApp Web", "Instagram", "LinkedIn",
            # browser actions
            "search the web", "play a song", "first Google result",
            "read the page", "create a GitHub repository",
            "confirmation", "type a draft", "send a message",
            # system + voice
            "system information", "battery", "Speak button (or F9)",
            "mute",
        ):
            self.assertIn(phrase, HELP_TEXT, phrase)


if __name__ == "__main__":
    unittest.main()
