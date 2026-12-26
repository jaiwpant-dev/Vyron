"""Alpha 0.4 offscreen UI smoke: Response panel + Execution Monitor.

Skipped automatically when PySide6 is not installed (headless CI without
Qt); the wording/state logic is covered by test_view_models.py. On the
user's Windows laptop PySide6 is present, so this runs there too.
"""

from __future__ import annotations

import json
import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover - environment dependent
    QApplication = None  # type: ignore[assignment]


class FakeAdapter:
    """App launcher that always succeeds and verifies."""

    def launch(self, app_id):
        from vyron.tools.app_launcher import LaunchOutcome

        return LaunchOutcome(True, f"Started {app_id}.", pid=1234)

    def is_running(self, app_id, pid):
        return True


class FakeBrainProvider:
    """Planner provider returning a fixed two-step JSON plan."""

    name = "Groq"
    model = "fake-model"

    def complete(self, system_prompt, user_prompt):
        if "spotify" in user_prompt.lower():
            return json.dumps(
                {
                    "steps": [],
                    "reply": "",
                    "refusal": "I cannot open Spotify yet. I can open "
                    "Calculator, Chrome and other listed apps.",
                }
            )
        return json.dumps(
            {
                "steps": [
                    {
                        "tool": "open_app",
                        "arguments": {"app_id": "calculator"},
                        "description": "Open calculator",
                    },
                    {"tool": "status", "arguments": {}, "description": "Report status"},
                ],
                "reply": "",
                "refusal": "",
            }
        )


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class UiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from vyron.app.main_window import MainWindow
        from vyron.app.theme import THEME
        from vyron.brain.planner import BrainPlanner
        from vyron.core.engine import VyronEngine
        from vyron.tools.builtin import HELP_TEXT_WITH_BRAIN, build_default_registry

        self.app.setStyleSheet(THEME.stylesheet())
        holder = {}
        registry = build_default_registry(
            status_provider=lambda: holder["engine"].status_summary(),
            app_adapter=FakeAdapter(),
            help_provider=lambda: HELP_TEXT_WITH_BRAIN,
        )
        planner = BrainPlanner(registry, [FakeBrainProvider()])
        self.engine = VyronEngine(
            registry, planner=planner, brain_status=planner.status_text
        )
        holder["engine"] = self.engine
        # Inject a deterministic voice controller: no Groq key, no
        # microphone, no speech. The smoke test must never touch the
        # real microphone/TTS or depend on the developer's .env.
        from vyron.voice.controller import VoiceController

        class _Recorder:
            started = False

            def start(self):
                self.started = True

            def stop(self):
                return b""

        class _NoKeySTT:
            def available(self):
                return False

            def transcribe(self, audio_wav):
                raise AssertionError("must not be called without a key")

        self.voice_recorder = _Recorder()
        voice = VoiceController(
            self.voice_recorder, _NoKeySTT(), tts=None, muted=True
        )
        self.window = MainWindow(self.engine, voice_controller=voice)
        self.window.show()

    def tearDown(self):
        self.window.close()
        self.engine.shutdown()
        self.app.processEvents()

    def _submit_and_wait(self, text):
        self.window.input.setText(text)
        self.window._submit()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            self.app.processEvents()
            task_id = self.window._current_task_id
            task = self.engine.get_task(task_id) if task_id else None
            if task is not None and task.status.is_terminal:
                # Let queued terminal events land in the widgets.
                for _ in range(20):
                    self.app.processEvents()
                    time.sleep(0.01)
                return task
            time.sleep(0.01)
        self.fail(f"task for {text!r} did not finish")

    def _assert_no_raw_wording(self):
        surfaces = [
            self.window.response.headline_text,
            self.window.response.body_text,
            self.window.monitor.header_text,
            self.window.monitor.meta_text,
            self.window.monitor.result_text,
            *self.window.monitor.step_texts(),
            *self.window.log_texts(),
        ]
        for text in surfaces:
            self.assertNotIn("verification:", text.lower(), text)
            self.assertNotIn("not_verified", text, text)

    def test_help_reply_in_response_panel(self):
        self._submit_and_wait("help")
        self.assertEqual(self.window.response.headline_text, "Done — checked")
        self.assertIn("I can currently", self.window.response.body_text)
        self.assertEqual(self.window.state_label_text, "Done — checked")
        self.assertEqual(self.window.orb.display_text, "DONE")
        self.assertFalse(self.window.monitor.stop_button.isEnabled())
        self.assertFalse(self.window.monitor.abort_button.isEnabled())
        self._assert_no_raw_wording()

    def test_brain_multi_step_monitor_and_response(self):
        self._submit_and_wait("bhai calculator khol de aur status bhi bata")
        steps = self.window.monitor.step_texts()
        self.assertEqual(len(steps), 2)
        self.assertIn("✓", steps[0])
        self.assertIn("Done, checked", steps[0])
        self.assertIn("2 of 2 steps done", self.window.monitor.meta_text)
        self.assertEqual(self.window.monitor.result_text, "Done — checked")
        self.assertIn("Started calculator", self.window.response.body_text)
        self.assertIn("Brain:", self.window.response.body_text)
        self._assert_no_raw_wording()

    def test_refusal_reason_in_response_panel(self):
        self._submit_and_wait("spotify kholo")
        self.assertEqual(self.window.response.headline_text, "Failed")
        self.assertIn("cannot open Spotify", self.window.response.body_text)
        self.assertEqual(self.window.orb.display_text, "ERROR")
        self._assert_no_raw_wording()

    def test_confirmation_panel_shows_and_cancel_works(self):
        import threading

        from vyron.core.confirmation import ConfirmationOutcome

        broker = self.engine.confirmation_broker
        self.assertFalse(self.window.confirmation.isVisible())
        holder = {}
        thread = threading.Thread(
            target=lambda: holder.setdefault(
                "outcome",
                broker.request(
                    "Create private GitHub repository 'my-project'?"
                ),
            ),
            daemon=True,
        )
        thread.start()
        deadline = time.monotonic() + 5
        while not self.window.confirmation.isVisible() \
                and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertTrue(self.window.confirmation.isVisible())
        self.assertIn(
            "my-project", self.window.confirmation.summary_text
        )
        self.window.confirmation.cancel_button.click()
        thread.join(5)
        self.assertIs(holder["outcome"], ConfirmationOutcome.CANCELLED)
        self.app.processEvents()
        self.assertFalse(self.window.confirmation.isVisible())

    def test_collapsing_monitor_and_log_defaults(self):
        # Alpha 0.14.1: Process panel hidden until toggled.
        self.assertFalse(self.window.process_panel.isVisible())
        self.window.nav_process_button.click()
        self.app.processEvents()
        self.assertTrue(self.window.process_panel.isVisible())
        self.assertTrue(self.window.monitor.body_visible)
        self.window.monitor._toggle_body()
        self.assertFalse(self.window.monitor.body_visible)
        self.window.monitor._toggle_body()
        self.assertTrue(self.window.monitor.body_visible)
        # Activity log starts collapsed; response panel is primary.
        self.assertFalse(self.window._log.isVisible())



    # -- Alpha 0.10.1 final-regression additions ---------------------------

    def test_status_reply_in_response_panel(self):
        self._submit_and_wait("status")
        self.assertEqual(self.window.response.headline_text, "Done — checked")
        self.assertIn("VYRON", self.window.response.body_text)
        self.assertIn("Brain:", self.window.response.body_text)
        self._assert_no_raw_wording()

    def test_mic_button_present_and_missing_key_degrades(self):
        self.assertTrue(self.window.mic_button.isVisible())
        self.assertIn("Speak (F9)", self.window.mic_button.text())
        self.window.mic_button.click()
        self.app.processEvents()
        # Honest panel, microphone never opened, typed path still fine.
        self.assertEqual(
            self.window.response.headline_text, "Voice input unavailable"
        )
        self.assertIn("Groq API key", self.window.response.body_text)
        self.assertFalse(self.voice_recorder.started)
        self._submit_and_wait("status")
        self.assertEqual(self.window.response.headline_text, "Done — checked")

    def test_floating_assistant_toggle(self):
        self.assertFalse(self.window._floating.isVisible())
        self.window._toggle_floating()
        self.app.processEvents()
        self.assertTrue(self.window._floating.isVisible())
        self.window._toggle_floating()
        self.app.processEvents()
        self.assertFalse(self.window._floating.isVisible())

    def test_window_title_shows_version(self):
        from vyron import __version__

        self.assertEqual(self.window.windowTitle(), f"VYRON {__version__}")


if __name__ == "__main__":
    unittest.main()
