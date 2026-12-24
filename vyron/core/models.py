"""Core data contracts: tasks, plan steps, tool specs, and results.

These types are the shared language of VYRON. The UI, planner, task runner,
tools, and storage all speak in these models; no layer passes ad-hoc dicts
as a contract. This module is plain Python and must never import Qt.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Mapping, Optional


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _new_id() -> str:
    return uuid.uuid4().hex


class SessionState(str, Enum):
    STANDBY = "standby"
    # Local wake word on: microphone open on-device only, waiting
    # to hear "hey VYRON" (Alpha 0.11). Distinct from STANDBY so the
    # listening indicator can never be confused with mic-closed.
    WAITING_FOR_WAKE_WORD = "waiting for wake word"
    LISTENING = "listening"
    THINKING = "thinking"
    EXECUTING = "executing"
    REPORTING = "reporting"
    STOPPED = "stopped"


class TaskStatus(str, Enum):
    QUEUED = "queued"
    PLANNING = "planning"
    WAITING_CONFIRMATION = "waiting_confirmation"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    STOPPED = "stopped"
    ABORTED = "aborted"

    @property
    def is_terminal(self) -> bool:
        return self in {
            TaskStatus.COMPLETED,
            TaskStatus.FAILED,
            TaskStatus.STOPPED,
            TaskStatus.ABORTED,
        }


class StepStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"

    @property
    def is_terminal(self) -> bool:
        return self in {StepStatus.COMPLETED, StepStatus.FAILED, StepStatus.SKIPPED}


class VerificationStatus(str, Enum):
    VERIFIED = "verified"
    NOT_VERIFIED = "not_verified"
    FAILED = "failed"
    NOT_APPLICABLE = "not_applicable"


class RiskTier(int, Enum):
    """Permission risk tiers. See docs/ARCHITECTURE.md section 7."""

    READ_ONLY = 0
    LOW = 1
    CONSEQUENTIAL = 2
    SENSITIVE = 3


class IllegalTransitionError(ValueError):
    """Raised when a state machine is asked to make an illegal transition."""


# Legal task transitions. Terminal states have no outgoing transitions.
TASK_TRANSITIONS: Mapping[TaskStatus, frozenset[TaskStatus]] = {
    TaskStatus.QUEUED: frozenset(
        {TaskStatus.PLANNING, TaskStatus.STOPPED, TaskStatus.ABORTED}
    ),
    TaskStatus.PLANNING: frozenset(
        {
            TaskStatus.WAITING_CONFIRMATION,
            TaskStatus.RUNNING,
            TaskStatus.FAILED,
            TaskStatus.STOPPED,
            TaskStatus.ABORTED,
        }
    ),
    TaskStatus.WAITING_CONFIRMATION: frozenset(
        {
            TaskStatus.RUNNING,
            TaskStatus.FAILED,
            TaskStatus.STOPPED,
            TaskStatus.ABORTED,
        }
    ),
    TaskStatus.RUNNING: frozenset(
        {
            TaskStatus.WAITING_CONFIRMATION,
            TaskStatus.COMPLETED,
            TaskStatus.FAILED,
            TaskStatus.STOPPED,
            TaskStatus.ABORTED,
        }
    ),
    TaskStatus.COMPLETED: frozenset(),
    TaskStatus.FAILED: frozenset(),
    TaskStatus.STOPPED: frozenset(),
    TaskStatus.ABORTED: frozenset(),
}

STEP_TRANSITIONS: Mapping[StepStatus, frozenset[StepStatus]] = {
    StepStatus.PENDING: frozenset({StepStatus.RUNNING, StepStatus.SKIPPED}),
    StepStatus.RUNNING: frozenset(
        {StepStatus.COMPLETED, StepStatus.FAILED, StepStatus.SKIPPED}
    ),
    StepStatus.COMPLETED: frozenset(),
    StepStatus.FAILED: frozenset(),
    StepStatus.SKIPPED: frozenset(),
}

SESSION_TRANSITIONS: Mapping[SessionState, frozenset[SessionState]] = {
    SessionState.WAITING_FOR_WAKE_WORD: frozenset(
        {SessionState.LISTENING, SessionState.STANDBY}
    ),
    SessionState.STANDBY: frozenset(
        {SessionState.LISTENING, SessionState.THINKING, SessionState.STOPPED}
    ),
    SessionState.LISTENING: frozenset(
        {SessionState.THINKING, SessionState.STANDBY, SessionState.STOPPED}
    ),
    SessionState.THINKING: frozenset(
        {
            SessionState.EXECUTING,
            SessionState.REPORTING,
            SessionState.STANDBY,
            SessionState.STOPPED,
        }
    ),
    SessionState.EXECUTING: frozenset(
        {SessionState.REPORTING, SessionState.STANDBY, SessionState.STOPPED}
    ),
    SessionState.REPORTING: frozenset({SessionState.STANDBY, SessionState.STOPPED}),
    SessionState.STOPPED: frozenset({SessionState.STANDBY}),
}


@dataclass
class PlanStep:
    """One planned action, bound to a registered tool."""

    description: str
    tool_name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    id: str = field(default_factory=_new_id)
    status: StepStatus = StepStatus.PENDING
    risk_tier: RiskTier = RiskTier.READ_ONLY
    requires_confirmation: bool = False
    cancellable: bool = True
    output_summary: str = ""
    error: str = ""
    verification: VerificationStatus = VerificationStatus.NOT_APPLICABLE

    def transition(self, new_status: StepStatus) -> None:
        if new_status not in STEP_TRANSITIONS[self.status]:
            raise IllegalTransitionError(
                f"PlanStep cannot move from {self.status.value} to {new_status.value}"
            )
        self.status = new_status


@dataclass
class Task:
    """A single user request and everything VYRON did about it."""

    original_request: str
    interpreted_intent: str = ""
    language: str = "en"
    id: str = field(default_factory=_new_id)
    status: TaskStatus = TaskStatus.QUEUED
    created_at: datetime = field(default_factory=_now)
    updated_at: datetime = field(default_factory=_now)
    plan_steps: list[PlanStep] = field(default_factory=list)
    active_step_id: Optional[str] = None
    result_summary: str = ""
    verification_result: VerificationStatus = VerificationStatus.NOT_APPLICABLE

    def transition(self, new_status: TaskStatus) -> None:
        if new_status not in TASK_TRANSITIONS[self.status]:
            raise IllegalTransitionError(
                f"Task cannot move from {self.status.value} to {new_status.value}"
            )
        self.status = new_status
        self.updated_at = _now()

    @property
    def completed_steps(self) -> list[PlanStep]:
        """Steps that actually ran to completion (partial effects)."""
        return [s for s in self.plan_steps if s.status is StepStatus.COMPLETED]


@dataclass(frozen=True)
class ArgumentSpec:
    """One typed tool argument."""

    type: type
    required: bool = True
    allowed_values: Optional[frozenset[Any]] = None
    description: str = ""
    # String constraints, enforced by the registry before execution.
    non_empty: bool = False
    max_length: Optional[int] = None


@dataclass(frozen=True)
class ToolSpec:
    """Declaration every tool must register before it can be used.

    ``verify`` is an optional post-action check receiving the tool arguments
    and its :class:`ToolResult`; it returns a :class:`VerificationStatus`.
    A tool without a verify hook is reported as ``not_verified`` when it
    claims success - VYRON never upgrades an unchecked claim to "done".
    """

    name: str
    description: str
    input_schema: Mapping[str, ArgumentSpec] = field(default_factory=dict)
    risk_tier: RiskTier = RiskTier.READ_ONLY
    cancellable: bool = True
    timeout_seconds: float = 30.0
    idempotent: bool = False
    verify: Optional[Callable[[Mapping[str, Any], "ToolResult"], VerificationStatus]] = None
    # Confirmation gate (Alpha 0.7). A tool declares that it needs the
    # user's explicit approval and how to summarise the exact action.
    # confirmation_mode "before": the runner asks before the step runs.
    # "during": the tool asks itself at the consequential moment (for
    # example after filling a form, before submitting it), through the
    # shared ConfirmationBroker; the runner must not also ask first.
    requires_confirmation: bool = False
    confirmation_mode: str = "before"
    confirmation_summary: Optional[Callable[[Mapping[str, Any]], str]] = None


@dataclass
class ToolResult:
    """Structured outcome of one tool execution."""

    success: bool
    output_summary: str = ""
    error: str = ""
    verification: VerificationStatus = VerificationStatus.NOT_APPLICABLE
    data: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def ok(cls, summary: str, **data: Any) -> "ToolResult":
        return cls(success=True, output_summary=summary, data=data)

    @classmethod
    def fail(cls, error: str) -> "ToolResult":
        return cls(
            success=False,
            error=error,
            verification=VerificationStatus.FAILED,
        )
