"""VYRON engine: session state, task submission, Stop/Abort.

The engine is the single entry point shared by the dashboard and the
floating assistant. Both interfaces submit text here and render the same
event stream; there is exactly one core, one task queue, and one
permission layer.
"""

from __future__ import annotations

import threading
import time
from typing import Optional

from vyron import __version__
from vyron.core.cancellation import CancellationToken, CancelKind
from vyron.core.events import Event, EventBus, EventType
from vyron.core.models import SessionState, Task
from vyron.core.planner import DeterministicPlanner, Planner
from vyron.core.task_runner import ConfirmCallback, TaskRunner
from vyron.tools.registry import ToolRegistry


class VyronEngine:
    def __init__(
        self,
        registry: ToolRegistry,
        bus: Optional[EventBus] = None,
        planner: Optional[Planner] = None,
        on_task_change=None,
        brain_status=None,
    ) -> None:
        self._brain_status = brain_status
        self.registry = registry
        self.bus = bus or EventBus()
        self._planner = planner or DeterministicPlanner(registry)
        self._runner = TaskRunner(registry, self._planner, self.bus, on_task_change)
        self._session_state = SessionState.STANDBY
        self._tasks: dict[str, Task] = {}
        self._tokens: dict[str, CancellationToken] = {}
        self._lock = threading.Lock()
        self.bus.subscribe(self._on_event)

    # -- session -----------------------------------------------------------

    @property
    def session_state(self) -> SessionState:
        return self._session_state

    def _set_session_state(self, state: SessionState) -> None:
        if state is self._session_state:
            return
        self._session_state = state
        self.bus.publish(
            Event(
                type=EventType.SESSION_STATE_CHANGED,
                message=state.value,
                session_state=state,
            )
        )

    def _on_event(self, event: Event) -> None:
        if event.type is EventType.TASK_CREATED:
            self._set_session_state(SessionState.THINKING)
        elif event.type is EventType.STEP_STARTED:
            self._set_session_state(SessionState.EXECUTING)
        elif event.type in (
            EventType.TASK_COMPLETED,
            EventType.TASK_FAILED,
            EventType.TASK_ABORTED,
        ):
            self._set_session_state(SessionState.REPORTING)
            self._set_session_state(SessionState.STANDBY)
        elif event.type is EventType.TASK_STOPPED:
            self._set_session_state(SessionState.STOPPED)
            self._set_session_state(SessionState.STANDBY)

    # -- tasks ---------------------------------------------------------------

    def submit(
        self, text: str, confirm: Optional[ConfirmCallback] = None
    ) -> Task:
        """Queue a text command. Returns immediately; watch events for progress."""
        task = Task(original_request=text)
        token = CancellationToken()
        with self._lock:
            self._tasks[task.id] = task
            self._tokens[task.id] = token
        self.bus.publish(
            Event(type=EventType.TASK_CREATED, task_id=task.id, message=text)
        )
        self._runner.submit(task, token, confirm)
        return task

    def stop(self, task_id: Optional[str] = None) -> bool:
        """STOP: interrupt the active (or named) task as safely as possible."""
        return self._cancel(CancelKind.STOP, task_id)

    def abort(self, task_id: Optional[str] = None) -> bool:
        """ABORT: cancel remaining steps of the active (or named) task."""
        return self._cancel(CancelKind.ABORT, task_id)

    def _cancel(self, kind: CancelKind, task_id: Optional[str]) -> bool:
        target_id = task_id
        if target_id is None:
            active = self._runner.active_task
            if active is not None:
                target_id = active.id
            else:
                queued = self._runner.queued_tasks()
                target_id = queued[0].id if queued else None
        if target_id is None:
            return False
        with self._lock:
            token = self._tokens.get(target_id)
            task = self._tasks.get(target_id)
        if token is None or task is None or task.status.is_terminal:
            return False
        token.request(kind)
        return True

    def get_task(self, task_id: str) -> Optional[Task]:
        with self._lock:
            return self._tasks.get(task_id)

    @property
    def active_task(self) -> Optional[Task]:
        return self._runner.active_task

    def queued_tasks(self) -> list[Task]:
        return self._runner.queued_tasks()

    def wait_for_task(self, task_id: str, timeout: float = 10.0) -> Task:
        """Block until a task reaches a terminal state (tests and CLI use)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            task = self.get_task(task_id)
            if task is None:
                raise KeyError(task_id)
            if task.status.is_terminal:
                return task
            time.sleep(0.01)
        raise TimeoutError(f"Task {task_id} did not finish within {timeout}s")

    def status_summary(self) -> str:
        active = self.active_task
        queued = len(self.queued_tasks())
        tools = ", ".join(sorted(s.name for s in self.registry.list_specs()))
        summary = (
            f"VYRON {__version__} is {self._session_state.value}. "
            f"Active task: {active.original_request if active else 'none'}. "
            f"Queued tasks: {queued}. Available tools: {tools}."
        )
        if self._brain_status is not None:
            summary += " " + self._brain_status()
        return summary

    def shutdown(self) -> None:
        self._runner.shutdown()
