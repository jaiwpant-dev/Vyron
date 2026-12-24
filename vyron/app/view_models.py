"""UI-ready formatting derived from core models. No business logic.

Alpha 0.4: every user-facing string is plain language. Raw core terms
such as "verification: verified" never reach the screen; outcomes read
"Done - checked", "Done - could not confirm", "Failed", "Stopped", or
"Aborted". This module is pure Python (no Qt) so the wording and the
monitor/response state logic are unit-testable headlessly.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from vyron.core.models import (
    PlanStep,
    SessionState,
    StepStatus,
    Task,
    TaskStatus,
    VerificationStatus,
)
from vyron.core.verification import plain_verification_label

_STEP_ICONS = {
    StepStatus.PENDING: "○",
    StepStatus.RUNNING: "▶",
    StepStatus.COMPLETED: "✓",
    StepStatus.FAILED: "✕",
    StepStatus.SKIPPED: "–",
}

_STEP_LABELS = {
    StepStatus.PENDING: "Waiting",
    StepStatus.RUNNING: "Running",
    StepStatus.COMPLETED: "Done",
    StepStatus.FAILED: "Failed",
    StepStatus.SKIPPED: "Skipped",
}

_SESSION_LABELS = {
    SessionState.STANDBY: "Standby",
    SessionState.WAITING_FOR_WAKE_WORD: "Waiting for wake word",
    SessionState.LISTENING: "Listening",
    SessionState.THINKING: "Thinking",
    SessionState.EXECUTING: "Working",
    SessionState.REPORTING: "Done",
    SessionState.STOPPED: "Stopped",
}


def verification_label(status: VerificationStatus) -> str:
    """Plain-language verification wording (shared with core events)."""
    return plain_verification_label(status)


def format_step(step: PlanStep) -> str:
    """One Execution Monitor line: icon, description, plain state."""
    icon = _STEP_ICONS[step.status]
    label = _STEP_LABELS[step.status]
    line = f"{icon}  {step.description} — {label}"
    if step.status is StepStatus.COMPLETED:
        line += f", {verification_label(step.verification)}"
    if step.status is StepStatus.RUNNING:
        line += f"  (tool: {step.tool_name})"
    if step.error and step.status in (StepStatus.FAILED, StepStatus.SKIPPED):
        line += f" — {step.error}"
    return line


def format_task_header(task: Task) -> str:
    """The current request, quoted, for the monitor header."""
    return f"“{task.original_request}”"


def progress_text(task: Task) -> str:
    """'Step 2 of 3' while running; '2 of 3 steps done' afterwards."""
    total = len(task.plan_steps)
    if total == 0:
        return "No steps yet" if not task.status.is_terminal else "No steps"
    done = sum(1 for s in task.plan_steps if s.status is StepStatus.COMPLETED)
    if task.status.is_terminal:
        return f"{done} of {total} step{'s' if total != 1 else ''} done"
    active_index = next(
        (i for i, s in enumerate(task.plan_steps, 1) if s.status is StepStatus.RUNNING),
        None,
    )
    if active_index is not None:
        return f"Step {active_index} of {total}"
    return f"{done} of {total} step{'s' if total != 1 else ''} done"


def active_tool_text(task: Task) -> str:
    """Name of the tool running right now, or an honest placeholder."""
    for step in task.plan_steps:
        if step.status is StepStatus.RUNNING:
            return f"Tool: {step.tool_name}"
    if task.status is TaskStatus.PLANNING:
        return "Tool: planning"
    if task.status.is_terminal:
        return "Tool: —"
    return "Tool: waiting"


def elapsed_text(task: Task, now: Optional[datetime] = None) -> str:
    """Elapsed time for the monitor, e.g. '0.4s', '12s', '1m 05s'."""
    end = task.updated_at if task.status.is_terminal else (now or datetime.now(timezone.utc))
    seconds = max(0.0, (end - task.created_at).total_seconds())
    if seconds < 10:
        return f"{seconds:.1f}s"
    if seconds < 60:
        return f"{int(seconds)}s"
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes}m {rest:02d}s"


def monitor_meta_text(task: Task, now: Optional[datetime] = None) -> str:
    """Progress, elapsed, and active tool for the monitor meta line."""
    return "  •  ".join(
        (progress_text(task), elapsed_text(task, now), active_tool_text(task))
    )


def outcome_label(task: Task) -> str:
    """Short plain-language outcome, e.g. 'Done — checked'."""
    if task.status is TaskStatus.COMPLETED:
        if task.verification_result is VerificationStatus.NOT_VERIFIED:
            return "Done — could not confirm"
        if task.verification_result is VerificationStatus.FAILED:
            return "Done — check failed"
        return "Done — checked"
    if task.status is TaskStatus.FAILED:
        return "Failed"
    if task.status is TaskStatus.STOPPED:
        return "Stopped"
    if task.status is TaskStatus.ABORTED:
        return "Aborted"
    if task.status is TaskStatus.PLANNING:
        return "Thinking…"
    if task.status is TaskStatus.QUEUED:
        return "Queued…"
    if task.status is TaskStatus.WAITING_CONFIRMATION:
        return "Waiting for your confirmation…"
    return "Working on it…"


def outcome_kind(task: Task) -> str:
    """Coarse outcome for orb/label colouring: done|error|stopped|active."""
    if task.status is TaskStatus.COMPLETED:
        return "done"
    if task.status is TaskStatus.FAILED:
        return "error"
    if task.status in (TaskStatus.STOPPED, TaskStatus.ABORTED):
        return "stopped"
    return "active"


def response_headline(task: Task) -> str:
    """Response panel headline: the outcome in plain language."""
    return outcome_label(task)


def response_body(task: Task) -> str:
    """Response panel body: VYRON's actual reply.

    Help/status text, refusal reasons, and multi-step summaries all
    arrive here via ``task.result_summary``; while a task is still
    running the body says what is happening instead of staying blank.
    """
    summary = (task.result_summary or "").strip()
    if not task.status.is_terminal:
        if task.status is TaskStatus.PLANNING:
            return "Understanding your request and building a plan…"
        if task.status is TaskStatus.QUEUED:
            return "Queued behind the current task."
        if task.status is TaskStatus.WAITING_CONFIRMATION:
            return (
                "Waiting for your confirmation above. Nothing "
                "consequential will happen until you press Confirm."
            )
        active = next(
            (s for s in task.plan_steps if s.status is StepStatus.RUNNING), None
        )
        if active is not None:
            return f"{active.description}…"
        return "Working on it…"
    if task.status is TaskStatus.COMPLETED:
        # "Done." alone adds nothing next to the headline.
        return "" if summary in ("", "Done.") else summary
    if task.status is TaskStatus.FAILED:
        return summary or "Something went wrong. Nothing was executed."
    # Stopped / aborted: summary already explains partial effects.
    return summary


def session_state_label(state: SessionState) -> str:
    """Plain state label shown next to the orb."""
    return _SESSION_LABELS[state]
