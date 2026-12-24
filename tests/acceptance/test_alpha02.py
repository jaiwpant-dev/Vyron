"""Alpha 0.2 acceptance scenarios, run against the real core with a fake
app-launcher adapter (Windows launching itself is verified on the target
laptop, not here).
"""

import unittest

from vyron.core.engine import VyronEngine
from vyron.core.models import TaskStatus, VerificationStatus
from vyron.tools.app_launcher import LaunchOutcome
from vyron.tools.builtin import build_default_registry


class FakeLauncher:
    def __init__(self, running=True):
        self.launched = []
        self._running = running

    def launch(self, app_id):
        self.launched.append(app_id)
        return LaunchOutcome(True, f"Started {app_id}.", pid=4242)

    def is_running(self, app_id, pid):
        return self._running


def make_engine(launcher=None):
    holder = {}
    registry = build_default_registry(
        status_provider=lambda: holder["engine"].status_summary(),
        app_adapter=launcher or FakeLauncher(),
    )
    engine = VyronEngine(registry)
    holder["engine"] = engine
    return engine


class TestAlpha02Acceptance(unittest.TestCase):
    def run_command(self, engine, text):
        task = engine.submit(text)
        return engine.wait_for_task(task.id, timeout=5)

    def test_help(self):
        engine = make_engine()
        done = self.run_command(engine, "help")
        engine.shutdown()
        self.assertEqual(done.status, TaskStatus.COMPLETED)
        self.assertIn("open calculator", done.result_summary)

    def test_status(self):
        engine = make_engine()
        done = self.run_command(engine, "status")
        engine.shutdown()
        self.assertEqual(done.status, TaskStatus.COMPLETED)
        self.assertIn("VYRON", done.result_summary)

    def test_open_calculator_english_and_hinglish(self):
        launcher = FakeLauncher()
        engine = make_engine(launcher)
        done = self.run_command(engine, "open calculator")
        self.assertEqual(done.status, TaskStatus.COMPLETED)
        self.assertEqual(done.verification_result, VerificationStatus.VERIFIED)
        done = self.run_command(engine, "notepad kholo")
        engine.shutdown()
        self.assertEqual(done.status, TaskStatus.COMPLETED)
        self.assertEqual(launcher.launched, ["calculator", "notepad"])

    def test_unverifiable_launch_reported_honestly(self):
        engine = make_engine(FakeLauncher(running=None))
        done = self.run_command(engine, "open calculator")
        engine.shutdown()
        self.assertEqual(done.status, TaskStatus.COMPLETED)
        self.assertEqual(done.verification_result, VerificationStatus.NOT_VERIFIED)

    def test_unknown_command_refused_no_action(self):
        launcher = FakeLauncher()
        engine = make_engine(launcher)
        done = self.run_command(engine, "send an email to my boss")
        engine.shutdown()
        self.assertEqual(done.status, TaskStatus.FAILED)
        self.assertIn("cannot do that yet", done.result_summary)
        self.assertEqual(launcher.launched, [])

    def test_closing_monitor_view_does_not_stop_task(self):
        # Core-level equivalent of closing the Execution Monitor: removing
        # an event subscriber mid-task must not affect execution.
        engine = make_engine()
        seen = []
        unsubscribe = engine.bus.subscribe(seen.append)
        task = engine.submit("help")
        unsubscribe()
        done = engine.wait_for_task(task.id, timeout=5)
        engine.shutdown()
        self.assertEqual(done.status, TaskStatus.COMPLETED)


if __name__ == "__main__":
    unittest.main()
