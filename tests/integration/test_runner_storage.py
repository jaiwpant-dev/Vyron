import threading
import time
import unittest

from vyron.core.engine import VyronEngine
from vyron.core.events import EventType
from vyron.core.models import (
    PlanStep,
    RiskTier,
    StepStatus,
    TaskStatus,
    ToolResult,
    ToolSpec,
    VerificationStatus,
)
from vyron.core.planner import Plan
from vyron.storage.db import Database
from vyron.storage.repositories import PreferenceRepository, TaskRepository
from vyron.tools.registry import ToolRegistry


class FakePlanner:
    """Plans fixed steps regardless of request text."""

    def __init__(self, steps):
        self._steps = steps

    def plan(self, request):
        # Fresh step objects per task so statuses do not leak between runs.
        steps = [
            PlanStep(
                description=s.description,
                tool_name=s.tool_name,
                arguments=dict(s.arguments),
                risk_tier=s.risk_tier,
                requires_confirmation=s.requires_confirmation,
                cancellable=s.cancellable,
            )
            for s in self._steps
        ]
        return Plan(intent="fake", language="en", steps=steps)


def make_engine(tools, steps):
    registry = ToolRegistry()
    for spec, fn in tools:
        registry.register(spec, fn)
    return VyronEngine(registry, planner=FakePlanner(steps))


def spec(name, **kwargs):
    kwargs.setdefault("timeout_seconds", 5.0)
    return ToolSpec(name=name, description=name, **kwargs)


class TestRunner(unittest.TestCase):
    def test_success_with_verification_and_event_order(self):
        def tool(args, token):
            result = ToolResult.ok("did it")
            result.verification = VerificationStatus.VERIFIED
            return result

        engine = make_engine(
            [(spec("act"), tool)],
            [PlanStep(description="act", tool_name="act")],
        )
        events = []
        engine.bus.subscribe(lambda e: events.append(e.type))
        task = engine.submit("go")
        done = engine.wait_for_task(task.id, timeout=5)
        engine.shutdown()
        self.assertEqual(done.status, TaskStatus.COMPLETED)
        self.assertEqual(done.verification_result, VerificationStatus.VERIFIED)
        order = [t for t in events if t is not EventType.SESSION_STATE_CHANGED]
        self.assertEqual(
            order,
            [
                EventType.TASK_CREATED,
                EventType.PLAN_READY,
                EventType.STEP_STARTED,
                EventType.VERIFICATION_COMPLETED,
                EventType.STEP_COMPLETED,
                EventType.TASK_COMPLETED,
            ],
        )

    def test_unverified_success_is_not_claimed_verified(self):
        engine = make_engine(
            [(spec("act"), lambda a, t: ToolResult.ok("maybe"))],
            [PlanStep(description="act", tool_name="act")],
        )
        task = engine.submit("go")
        done = engine.wait_for_task(task.id, timeout=5)
        engine.shutdown()
        self.assertEqual(done.status, TaskStatus.COMPLETED)
        self.assertEqual(done.verification_result, VerificationStatus.NOT_VERIFIED)

    def test_tool_failure_fails_task_and_skips_rest(self):
        engine = make_engine(
            [
                (spec("bad"), lambda a, t: ToolResult.fail("boom")),
                (spec("later"), lambda a, t: ToolResult.ok("never")),
            ],
            [
                PlanStep(description="bad", tool_name="bad"),
                PlanStep(description="later", tool_name="later"),
            ],
        )
        task = engine.submit("go")
        done = engine.wait_for_task(task.id, timeout=5)
        engine.shutdown()
        self.assertEqual(done.status, TaskStatus.FAILED)
        self.assertEqual(done.plan_steps[1].status, StepStatus.SKIPPED)

    def test_timeout_fails_step(self):
        def slow(args, token):
            time.sleep(2)
            return ToolResult.ok("late")

        engine = make_engine(
            [(spec("slow", timeout_seconds=0.2), slow)],
            [PlanStep(description="slow", tool_name="slow")],
        )
        task = engine.submit("go")
        done = engine.wait_for_task(task.id, timeout=5)
        engine.shutdown()
        self.assertEqual(done.status, TaskStatus.FAILED)
        self.assertIn("timed out", done.result_summary)

    def test_stop_interrupts_cancellable_step(self):
        started = threading.Event()

        def slow(args, token):
            started.set()
            token.wait(5)
            return ToolResult.ok("finished anyway")

        engine = make_engine(
            [(spec("slow", cancellable=True), slow)],
            [PlanStep(description="slow", tool_name="slow", cancellable=True)],
        )
        task = engine.submit("go")
        self.assertTrue(started.wait(2))
        self.assertTrue(engine.stop())
        done = engine.wait_for_task(task.id, timeout=5)
        engine.shutdown()
        self.assertEqual(done.status, TaskStatus.STOPPED)

    def test_stop_waits_for_non_cancellable_step(self):
        started = threading.Event()

        def work(args, token):
            started.set()
            time.sleep(0.4)
            return ToolResult.ok("completed work")

        engine = make_engine(
            [(spec("work", cancellable=False), work)],
            [PlanStep(description="work", tool_name="work", cancellable=False)],
        )
        task = engine.submit("go")
        self.assertTrue(started.wait(2))
        engine.stop()
        done = engine.wait_for_task(task.id, timeout=5)
        engine.shutdown()
        self.assertEqual(done.status, TaskStatus.STOPPED)
        # The non-cancellable step honestly shows as completed.
        self.assertEqual(done.plan_steps[0].status, StepStatus.COMPLETED)
        self.assertIn("Completed before cancellation", done.result_summary)

    def test_abort_cancels_remaining_steps(self):
        started = threading.Event()

        def first(args, token):
            started.set()
            time.sleep(0.3)
            return ToolResult.ok("first done")

        engine = make_engine(
            [
                (spec("first"), first),
                (spec("second"), lambda a, t: ToolResult.ok("second done")),
            ],
            [
                PlanStep(description="first", tool_name="first"),
                PlanStep(description="second", tool_name="second"),
            ],
        )
        task = engine.submit("go")
        self.assertTrue(started.wait(2))
        engine.abort()
        done = engine.wait_for_task(task.id, timeout=5)
        engine.shutdown()
        self.assertEqual(done.status, TaskStatus.ABORTED)
        self.assertEqual(done.plan_steps[0].status, StepStatus.COMPLETED)
        self.assertEqual(done.plan_steps[1].status, StepStatus.SKIPPED)

    def test_confirmation_denied_does_not_run_tool(self):
        ran = []

        def tool(args, token):
            ran.append(True)
            return ToolResult.ok("ran")

        step = PlanStep(
            description="risky",
            tool_name="risky",
            risk_tier=RiskTier.CONSEQUENTIAL,
            requires_confirmation=True,
        )
        engine = make_engine(
            [(spec("risky", risk_tier=RiskTier.CONSEQUENTIAL), tool)], [step]
        )
        task = engine.submit("go", confirm=lambda t, s: False)
        done = engine.wait_for_task(task.id, timeout=5)
        engine.shutdown()
        self.assertEqual(ran, [])
        # Alpha 0.7: cancelling at the gate is a clean stop, not a failure.
        self.assertEqual(done.status, TaskStatus.STOPPED)
        self.assertEqual(done.plan_steps[0].status, StepStatus.SKIPPED)

    def test_one_active_task_queue(self):
        gate = threading.Event()

        def blocker(args, token):
            gate.wait(5)
            return ToolResult.ok("done")

        engine = make_engine(
            [(spec("block"), blocker)],
            [PlanStep(description="block", tool_name="block")],
        )
        first = engine.submit("one")
        second = engine.submit("two")
        time.sleep(0.2)
        self.assertIsNotNone(engine.active_task)
        self.assertEqual(len(engine.queued_tasks()), 1)
        gate.set()
        self.assertEqual(engine.wait_for_task(first.id, 5).status, TaskStatus.COMPLETED)
        self.assertEqual(engine.wait_for_task(second.id, 5).status, TaskStatus.COMPLETED)
        engine.shutdown()


class TestStorage(unittest.TestCase):
    def test_task_round_trip_and_clear_history(self):
        db = Database(":memory:")
        repo = TaskRepository(db)
        engine = make_engine(
            [(spec("act"), lambda a, t: ToolResult.ok("did it"))],
            [PlanStep(description="act", tool_name="act")],
        )
        engine.bus.subscribe(repo.save_event)
        task = engine.submit("go")
        done = engine.wait_for_task(task.id, timeout=5)
        engine.shutdown()
        repo.save_task(done)

        stored = repo.get_task(task.id)
        self.assertIsNotNone(stored)
        self.assertEqual(stored["status"], "completed")
        self.assertEqual(len(stored["plan_steps"]), 1)
        self.assertEqual(len(repo.list_tasks()), 1)

        repo.clear_history()
        self.assertEqual(repo.list_tasks(), [])
        db.close()

    def test_preferences_round_trip(self):
        db = Database(":memory:")
        prefs = PreferenceRepository(db)
        self.assertIsNone(prefs.get("language"))
        prefs.set("language", "hi-Latn")
        self.assertEqual(prefs.get("language"), "hi-Latn")
        prefs.set("language", "en")
        self.assertEqual(prefs.get("language"), "en")
        db.close()


if __name__ == "__main__":
    unittest.main()
