"""Alpha 0.4: plain-language wording and monitor/response state logic.

Pure-Python tests (no Qt): the Response panel headline/body mapping,
verification wording, step lines, progress, active tool, and elapsed
time must never leak raw core terms such as "verification: verified".
"""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from vyron.app.view_models import (
    active_tool_text,
    elapsed_text,
    format_step,
    format_task_header,
    monitor_meta_text,
    outcome_kind,
    outcome_label,
    progress_text,
    response_body,
    response_headline,
    session_state_label,
    verification_label,
)
from vyron.core.models import (
    PlanStep,
    SessionState,
    StepStatus,
    Task,
    TaskStatus,
    VerificationStatus,
)
from vyron.core.verification import plain_verification_label


def make_task(status=TaskStatus.COMPLETED, summary="", verification=None, steps=()):
    task = Task(original_request="mujhe kuch likhna hai")
    task.status = status
    task.result_summary = summary
    if verification is not None:
        task.verification_result = verification
    task.plan_steps = list(steps)
    return task


def make_step(status=StepStatus.COMPLETED, verification=VerificationStatus.VERIFIED, **kw):
    step = PlanStep(description="Open notepad", tool_name="open_app", **kw)
    step.status = status
    step.verification = verification
    return step


class VerificationWordingTests(unittest.TestCase):
    def test_plain_labels(self):
        self.assertEqual(verification_label(VerificationStatus.VERIFIED), "checked")
        self.assertEqual(
            verification_label(VerificationStatus.NOT_VERIFIED), "could not confirm"
        )
        self.assertEqual(verification_label(VerificationStatus.FAILED), "check failed")
        self.assertEqual(
            plain_verification_label(VerificationStatus.NOT_APPLICABLE),
            "no check needed",
        )

    def test_no_raw_terms_anywhere(self):
        texts = [
            format_step(make_step()),
            format_step(make_step(StepStatus.RUNNING)),
            outcome_label(make_task(verification=VerificationStatus.VERIFIED)),
            outcome_label(make_task(verification=VerificationStatus.NOT_VERIFIED)),
        ]
        for text in texts:
            self.assertNotIn("verification", text.lower())
            self.assertNotIn("not_verified", text)


class OutcomeTests(unittest.TestCase):
    def test_completed_checked(self):
        task = make_task(verification=VerificationStatus.VERIFIED)
        self.assertEqual(outcome_label(task), "Done — checked")
        self.assertEqual(outcome_kind(task), "done")

    def test_completed_could_not_confirm(self):
        task = make_task(verification=VerificationStatus.NOT_VERIFIED)
        self.assertEqual(outcome_label(task), "Done — could not confirm")

    def test_failed_stopped_aborted(self):
        self.assertEqual(outcome_label(make_task(TaskStatus.FAILED)), "Failed")
        self.assertEqual(outcome_kind(make_task(TaskStatus.FAILED)), "error")
        self.assertEqual(outcome_label(make_task(TaskStatus.STOPPED)), "Stopped")
        self.assertEqual(outcome_label(make_task(TaskStatus.ABORTED)), "Aborted")
        self.assertEqual(outcome_kind(make_task(TaskStatus.ABORTED)), "stopped")

    def test_active_states(self):
        self.assertEqual(outcome_label(make_task(TaskStatus.PLANNING)), "Thinking…")
        self.assertEqual(outcome_label(make_task(TaskStatus.RUNNING)), "Working on it…")
        self.assertEqual(outcome_kind(make_task(TaskStatus.RUNNING)), "active")


class ResponseTextTests(unittest.TestCase):
    def test_help_and_status_body_is_the_reply(self):
        task = make_task(summary="I can currently: show this help…")
        self.assertEqual(response_headline(task), "Done — checked")
        self.assertIn("show this help", response_body(task))

    def test_refusal_reason_is_body(self):
        task = make_task(
            TaskStatus.FAILED, summary="I cannot open Chrome yet; only Calculator and Notepad."
        )
        self.assertEqual(response_headline(task), "Failed")
        self.assertIn("cannot open Chrome", response_body(task))

    def test_multi_step_summary_body(self):
        task = make_task(summary="Started calculator. VYRON is standby. Brain: Groq.")
        self.assertIn("Brain: Groq", response_body(task))

    def test_bare_done_body_is_empty(self):
        self.assertEqual(response_body(make_task(summary="Done.")), "")

    def test_running_body_names_active_step(self):
        task = make_task(
            TaskStatus.RUNNING, steps=[make_step(StepStatus.RUNNING)]
        )
        self.assertEqual(response_body(task), "Open notepad…")

    def test_planning_body(self):
        self.assertIn("plan", response_body(make_task(TaskStatus.PLANNING)))


class MonitorTextTests(unittest.TestCase):
    def test_step_lines(self):
        self.assertEqual(
            format_step(make_step()), "✓  Open notepad — Done, checked"
        )
        running = format_step(make_step(StepStatus.RUNNING))
        self.assertIn("▶", running)
        self.assertIn("Running", running)
        self.assertIn("tool: open_app", running)
        self.assertIn("○", format_step(make_step(StepStatus.PENDING)))
        failed = make_step(StepStatus.FAILED)
        failed.error = "Could not start notepad."
        self.assertIn("✕", format_step(failed))
        self.assertIn("Could not start", format_step(failed))
        self.assertIn("–", format_step(make_step(StepStatus.SKIPPED)))

    def test_header_quotes_request(self):
        self.assertEqual(format_task_header(make_task()), "“mujhe kuch likhna hai”")

    def test_progress_and_active_tool(self):
        steps = [make_step(), make_step(StepStatus.RUNNING), make_step(StepStatus.PENDING)]
        task = make_task(TaskStatus.RUNNING, steps=steps)
        self.assertEqual(progress_text(task), "Step 2 of 3")
        self.assertEqual(active_tool_text(task), "Tool: open_app")
        done = make_task(TaskStatus.COMPLETED, steps=[make_step(), make_step()])
        self.assertEqual(progress_text(done), "2 of 2 steps done")
        self.assertEqual(active_tool_text(done), "Tool: —")

    def test_elapsed_formats(self):
        task = make_task(TaskStatus.RUNNING)
        start = datetime(2026, 12, 24, tzinfo=timezone.utc)
        task.created_at = start
        self.assertEqual(elapsed_text(task, start + timedelta(seconds=0.42)), "0.4s")
        self.assertEqual(elapsed_text(task, start + timedelta(seconds=12.9)), "12s")
        self.assertEqual(elapsed_text(task, start + timedelta(seconds=65)), "1m 05s")
        self.assertIn("Step", monitor_meta_text(
            make_task(TaskStatus.RUNNING, steps=[make_step(StepStatus.RUNNING)]),
            start + timedelta(seconds=1),
        ))

    def test_session_labels(self):
        self.assertEqual(session_state_label(SessionState.STANDBY), "Standby")
        self.assertEqual(session_state_label(SessionState.EXECUTING), "Working")
        self.assertEqual(session_state_label(SessionState.REPORTING), "Done")
        self.assertEqual(session_state_label(SessionState.STOPPED), "Stopped")


if __name__ == "__main__":
    unittest.main()
