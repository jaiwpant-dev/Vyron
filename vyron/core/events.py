"""Typed events and the event bus.

Every state change in the core is published as a typed event. The dashboard,
floating assistant, orb, and Execution Monitor all render from this single
stream, so the interfaces can never disagree about what VYRON is doing.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Callable, Optional

from vyron.core.models import SessionState


class EventType(str, Enum):
    SESSION_STATE_CHANGED = "session_state_changed"
    TASK_CREATED = "task_created"
    PLAN_READY = "plan_ready"
    CONFIRMATION_REQUESTED = "confirmation_requested"
    STEP_STARTED = "step_started"
    STEP_PROGRESS = "step_progress"
    STEP_COMPLETED = "step_completed"
    STEP_FAILED = "step_failed"
    VERIFICATION_COMPLETED = "verification_completed"
    TASK_COMPLETED = "task_completed"
    TASK_FAILED = "task_failed"
    TASK_STOPPED = "task_stopped"
    TASK_ABORTED = "task_aborted"
    SPEECH_STARTED = "speech_started"
    SPEECH_STOPPED = "speech_stopped"
    ERROR_RAISED = "error_raised"


@dataclass(frozen=True)
class Event:
    type: EventType
    task_id: Optional[str] = None
    step_id: Optional[str] = None
    message: str = ""
    session_state: Optional[SessionState] = None
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


EventHandler = Callable[[Event], None]


class EventBus:
    """Thread-safe synchronous pub/sub for core events.

    Handlers run on the publisher's thread. UI code must bridge to its own
    thread (see vyron.app.qt_adapter); a slow handler must never be
    subscribed directly if it could block the task runner.
    """

    def __init__(self) -> None:
        self._handlers: list[EventHandler] = []
        self._lock = threading.Lock()

    def subscribe(self, handler: EventHandler) -> Callable[[], None]:
        with self._lock:
            self._handlers.append(handler)

        def unsubscribe() -> None:
            with self._lock:
                if handler in self._handlers:
                    self._handlers.remove(handler)

        return unsubscribe

    def publish(self, event: Event) -> None:
        with self._lock:
            handlers = list(self._handlers)
        for handler in handlers:
            try:
                handler(event)
            except Exception:
                # A broken subscriber must not break task execution.
                continue
