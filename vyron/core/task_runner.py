"""Task runner: executes plans step by step, off the calling thread.

One active task at a time; further tasks queue visibly. Every step emits
events, is verified after execution, and records partial effects when a
task is stopped or aborted. See vyron.core.cancellation for the exact
Stop vs Abort semantics.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

from vyron.core.cancellation import CancellationToken, CancelKind
from vyron.core.confirmation import (
    DEFAULT_CONFIRMATION_TIMEOUT_SECONDS,
    ConfirmationBroker,
    ConfirmationOutcome,
)
from vyron.core.events import Event, EventBus, EventType
from vyron.core.models import (
    PlanStep,
    StepStatus,
    Task,
    TaskStatus,
    ToolResult,
    VerificationStatus,
)
from vyron.core.planner import Planner, Refusal
from vyron.core.verification import plain_verification_label, verify_step
from vyron.tools.registry import RegistryError, ToolRegistry

ConfirmCallback = Callable[[Task, PlanStep], bool]
ChangeCallback = Callable[[Task], None]

_POLL_SECONDS = 0.01

# Tools whose output is local-only: shown in the Response panel, never
# written to the event/activity log (page text, typed/message text).
_LOCAL_ONLY_TOOLS = {"read_current_page", "type_into_page", "send_message"}

# Generic step labels for local-only tools, used in every event and
# summary so typed/message text can never leak through a description.
_SAFE_STEP_LABELS = {
    "read_current_page": "Read the current browser page",
    "type_into_page": "Type a draft into the current page",
    "send_message": (
        "Send a message in the current browser chat "
        "(confirmation required)"
    ),
}


def _safe_step_label(step: PlanStep) -> str:
    return _SAFE_STEP_LABELS.get(step.tool_name, step.description)


@dataclass
class _QueuedTask:
    task: Task
    token: CancellationToken
    confirm: Optional[ConfirmCallback]


class TaskRunner:
    def __init__(
        self,
        registry: ToolRegistry,
        planner: Planner,
        bus: EventBus,
        on_change: Optional[ChangeCallback] = None,
        confirmation_broker: Optional[ConfirmationBroker] = None,
        confirmation_timeout_seconds: float = (
            DEFAULT_CONFIRMATION_TIMEOUT_SECONDS
        ),
    ) -> None:
        self._registry = registry
        self._planner = planner
        self._bus = bus
        self._on_change = on_change
        self._broker = confirmation_broker
        self._confirmation_timeout = confirmation_timeout_seconds
        self._queue: list[_QueuedTask] = []
        self._active: Optional[_QueuedTask] = None
        self._condition = threading.Condition()
        self._worker: Optional[threading.Thread] = None
        self._shutdown = False

    # -- queue management -------------------------------------------------

    def submit(
        self,
        task: Task,
        token: CancellationToken,
        confirm: Optional[ConfirmCallback] = None,
    ) -> None:
        with self._condition:
            self._queue.append(_QueuedTask(task, token, confirm))
            if self._worker is None or not self._worker.is_alive():
                self._shutdown = False
                self._worker = threading.Thread(
                    target=self._work_loop, name="vyron-task-runner", daemon=True
                )
                self._worker.start()
            self._condition.notify()

    @property
    def active_task(self) -> Optional[Task]:
        with self._condition:
            return self._active.task if self._active else None

    def queued_tasks(self) -> list[Task]:
        with self._condition:
            return [item.task for item in self._queue]

    def shutdown(self, timeout: float = 2.0) -> None:
        with self._condition:
            self._shutdown = True
            self._condition.notify()
        if self._worker is not None:
            self._worker.join(timeout)

    # -- worker ------------------------------------------------------------

    def _work_loop(self) -> None:
        while True:
            with self._condition:
                while not self._queue and not self._shutdown:
                    self._condition.wait()
                if self._shutdown and not self._queue:
                    return
                item = self._queue.pop(0)
                self._active = item
            try:
                self._run(item)
            except Exception as exc:  # never let the worker die silently
                task = item.task
                if not task.status.is_terminal:
                    task.result_summary = f"Internal error: {exc}"
                    try:
                        task.transition(TaskStatus.FAILED)
                    except Exception:
                        pass
                    self._emit(EventType.TASK_FAILED, task, task.result_summary)
                    self._changed(task)
            finally:
                with self._condition:
                    self._active = None

    def _run(self, item: _QueuedTask) -> None:
        task, token = item.task, item.token
        if task.status.is_terminal:
            return
        if token.is_cancelled:
            self._finish_cancelled(task, token)
            return

        task.transition(TaskStatus.PLANNING)
        self._changed(task)
        planned = self._planner.plan(task.original_request)
        if isinstance(planned, Refusal):
            task.language = planned.language
            task.result_summary = planned.reason
            task.transition(TaskStatus.FAILED)
            self._emit(EventType.TASK_FAILED, task, planned.reason)
            self._changed(task)
            return

        task.interpreted_intent = planned.intent
        task.language = planned.language
        task.plan_steps = planned.steps
        self._emit(EventType.PLAN_READY, task, f"Plan ready: {planned.intent}")
        self._changed(task)

        if token.is_cancelled:
            self._skip_remaining(task)
            self._finish_cancelled(task, token)
            return

        task.transition(TaskStatus.RUNNING)
        self._changed(task)

        for step in task.plan_steps:
            if token.abort_requested or token.stop_requested:
                self._skip_remaining(task)
                self._finish_cancelled(task, token)
                return
            outcome = self._run_step(item, step)
            if outcome == "cancelled":
                self._skip_remaining(task)
                self._finish_cancelled(task, token)
                return
            if outcome == "failed":
                self._skip_remaining(task)
                task.transition(TaskStatus.FAILED)
                self._emit(EventType.TASK_FAILED, task, task.result_summary)
                self._changed(task)
                return
            if outcome == "declined":
                # User cancelled at the confirmation gate: the step was
                # skipped and nothing ran. That is a clean stop, not a
                # failure.
                self._skip_remaining(task)
                task.transition(TaskStatus.STOPPED)
                self._emit(EventType.TASK_STOPPED, task, task.result_summary)
                self._changed(task)
                return

        summaries = [s.output_summary for s in task.plan_steps if s.output_summary]
        # A planner reply could echo typed/message text; local-only
        # tasks report only the tool's own redacted summary.
        if planned.reply and not any(
            s.tool_name in _LOCAL_ONLY_TOOLS for s in task.plan_steps
        ):
            summaries.insert(0, planned.reply)
        task.result_summary = " ".join(summaries) or "Done."
        task.verification_result = self._overall_verification(task)
        task.transition(TaskStatus.COMPLETED)
        # Local-only output (page text, typed text) is shown in the
        # Response panel only; it never enters the event/activity log.
        completed_message = (
            "Done (details in the Response panel)."
            if any(s.tool_name in _LOCAL_ONLY_TOOLS for s in task.plan_steps)
            else task.result_summary
        )
        self._emit(EventType.TASK_COMPLETED, task, completed_message)
        self._changed(task)

    def _ask_confirmation(
        self, item: _QueuedTask, step: PlanStep, spec, arguments
    ) -> ConfirmationOutcome:
        """Pause in WAITING_CONFIRMATION until the user answers.

        Uses the shared broker (UI panel) when wired, else a legacy
        per-submit confirm callback, else refuses honestly. Timeout
        and Stop/Abort both cancel without executing.
        """
        task, token = item.task, item.token
        summary = step.description
        if spec.confirmation_summary is not None:
            try:
                summary = spec.confirmation_summary(arguments) or summary
            except Exception:
                pass
        task.transition(TaskStatus.WAITING_CONFIRMATION)
        self._emit(
            EventType.CONFIRMATION_REQUESTED,
            task,
            # The exact summary is panel-only for local-only tools;
            # events/activity/history get a generic line.
            "Confirmation required."
            if step.tool_name in _LOCAL_ONLY_TOOLS
            else f"Confirmation required: {summary}",
            step,
        )
        self._changed(task)
        try:
            if item.confirm is not None:
                return self._ask_via_callback(item, step)
            if self._broker is not None:
                return self._broker.request(
                    summary,
                    timeout_seconds=self._confirmation_timeout,
                    token=token,
                )
            return ConfirmationOutcome.CANCELLED
        finally:
            if task.status is TaskStatus.WAITING_CONFIRMATION:
                task.transition(TaskStatus.RUNNING)
                self._changed(task)

    def _ask_via_callback(
        self, item: _QueuedTask, step: PlanStep
    ) -> ConfirmationOutcome:
        """Legacy confirm callback, with the same timeout/stop rules."""
        holder: dict[str, bool] = {}

        def ask() -> None:
            try:
                holder["approved"] = bool(item.confirm(item.task, step))
            except Exception:
                holder["approved"] = False

        thread = threading.Thread(
            target=ask, name="vyron-confirm", daemon=True
        )
        thread.start()
        deadline = time.monotonic() + self._confirmation_timeout
        while thread.is_alive():
            if item.token.is_cancelled:
                return ConfirmationOutcome.STOPPED
            if time.monotonic() >= deadline:
                return ConfirmationOutcome.TIMED_OUT
            thread.join(_POLL_SECONDS)
        return (
            ConfirmationOutcome.APPROVED
            if holder.get("approved")
            else ConfirmationOutcome.CANCELLED
        )

    def _run_step(self, item: _QueuedTask, step: PlanStep) -> str:
        """Run one step. Returns 'ok', 'failed', or 'cancelled'."""
        task, token = item.task, item.token
        try:
            spec = self._registry.get_spec(step.tool_name)
            arguments = self._registry.validate_arguments(step.tool_name, step.arguments)
            tool = self._registry.get_tool(step.tool_name)
        except RegistryError as exc:
            step.transition(StepStatus.RUNNING)
            step.error = str(exc)
            step.verification = VerificationStatus.FAILED
            step.transition(StepStatus.FAILED)
            task.result_summary = str(exc)
            self._emit(EventType.STEP_FAILED, task, str(exc), step)
            self._changed(task)
            return "failed"

        if step.requires_confirmation:
            outcome = self._ask_confirmation(item, step, spec, arguments)
            if outcome is ConfirmationOutcome.STOPPED or token.is_cancelled:
                return "cancelled"
            if not outcome.approved:
                step.transition(StepStatus.SKIPPED)
                if outcome is ConfirmationOutcome.TIMED_OUT:
                    step.error = "No confirmation within the time limit."
                    task.result_summary = (
                        f"Cancelled: no confirmation for "
                        f"'{_safe_step_label(step)}' within "
                        f"{self._confirmation_timeout:g} seconds. "
                        "Nothing was executed."
                    )
                else:
                    step.error = "Not confirmed by the user."
                    task.result_summary = (
                        f"Cancelled by you before running: "
                        f"{_safe_step_label(step)}. Nothing was executed."
                    )
                self._changed(task)
                return "declined"

        task.active_step_id = step.id
        step.transition(StepStatus.RUNNING)
        self._emit(
            EventType.STEP_STARTED, task, _safe_step_label(step), step
        )
        self._changed(task)

        result_holder: dict[str, ToolResult] = {}

        def execute() -> None:
            try:
                result_holder["result"] = tool(arguments, token)
            except Exception as exc:
                result_holder["result"] = ToolResult.fail(f"{type(exc).__name__}: {exc}")

        thread = threading.Thread(
            target=execute, name=f"vyron-tool-{step.tool_name}", daemon=True
        )
        thread.start()
        deadline = time.monotonic() + spec.timeout_seconds
        timed_out = False
        while thread.is_alive():
            if token.stop_requested and spec.cancellable:
                step.error = "Stopped by the user."
                step.transition(StepStatus.SKIPPED)
                task.active_step_id = None
                self._changed(task)
                return "cancelled"
            if time.monotonic() >= deadline:
                timed_out = True
                break
            thread.join(_POLL_SECONDS)

        task.active_step_id = None
        if timed_out:
            step.error = f"Timed out after {spec.timeout_seconds:g} seconds."
            step.verification = VerificationStatus.FAILED
            step.transition(StepStatus.FAILED)
            task.result_summary = f"{_safe_step_label(step)} timed out."
            self._emit(EventType.STEP_FAILED, task, step.error, step)
            self._changed(task)
            return "failed"

        result = result_holder.get("result", ToolResult.fail("Tool produced no result."))
        step.output_summary = result.output_summary
        step.error = result.error
        step.verification = verify_step(spec, arguments, result)
        self._emit(
            EventType.VERIFICATION_COMPLETED,
            task,
            f"{_safe_step_label(step)}: "
            f"{plain_verification_label(step.verification)}",
            step,
        )
        if result.success:
            step.transition(StepStatus.COMPLETED)
            self._emit(
                EventType.STEP_COMPLETED,
                task,
                "Done (details in the Response panel)."
                if step.tool_name in _LOCAL_ONLY_TOOLS
                else result.output_summary,
                step,
            )
            self._changed(task)
            # ABORT lets the current step finish, then cancels the rest.
            return "cancelled" if token.is_cancelled else "ok"
        step.transition(StepStatus.FAILED)
        task.result_summary = result.error or f"{step.description} failed."
        self._emit(EventType.STEP_FAILED, task, task.result_summary, step)
        self._changed(task)
        return "cancelled" if token.is_cancelled else "failed"

    # -- helpers -------------------------------------------------------------

    def _skip_remaining(self, task: Task) -> None:
        for step in task.plan_steps:
            if step.status is StepStatus.PENDING:
                step.transition(StepStatus.SKIPPED)
        task.active_step_id = None

    def _finish_cancelled(self, task: Task, token: CancellationToken) -> None:
        done = [_safe_step_label(s) for s in task.completed_steps]
        partial = f" Completed before cancellation: {', '.join(done)}." if done else ""
        if token.kind is CancelKind.ABORT:
            task.result_summary = f"Aborted. Remaining steps were cancelled.{partial}"
            task.transition(TaskStatus.ABORTED)
            self._emit(EventType.TASK_ABORTED, task, task.result_summary)
        else:
            task.result_summary = f"Stopped.{partial}"
            task.transition(TaskStatus.STOPPED)
            self._emit(EventType.TASK_STOPPED, task, task.result_summary)
        task.verification_result = self._overall_verification(task)
        self._changed(task)

    @staticmethod
    def _overall_verification(task: Task) -> VerificationStatus:
        done = task.completed_steps
        if not done:
            return VerificationStatus.NOT_APPLICABLE
        if all(s.verification is VerificationStatus.VERIFIED for s in done):
            return VerificationStatus.VERIFIED
        if any(s.verification is VerificationStatus.FAILED for s in done):
            return VerificationStatus.FAILED
        return VerificationStatus.NOT_VERIFIED

    def _emit(
        self,
        event_type: EventType,
        task: Task,
        message: str = "",
        step: Optional[PlanStep] = None,
    ) -> None:
        self._bus.publish(
            Event(
                type=event_type,
                task_id=task.id,
                step_id=step.id if step else None,
                message=message,
            )
        )

    def _changed(self, task: Task) -> None:
        if self._on_change is not None:
            try:
                self._on_change(task)
            except Exception:
                pass
