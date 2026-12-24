"""Confirmation gate for consequential actions (Alpha 0.7).

A tool (or the task runner, before a step) asks the user to approve one
exact action, described in plain language. The request blocks the
asking worker thread - never the UI - until the user confirms or
cancels in the app, the timeout expires, or Stop/Abort is pressed.
Every non-approval outcome means the action does not happen.

The broker is plain Python and headless-testable: tests approve or
cancel from another thread, exactly like the Qt panel does. The UI
subscribes with :meth:`ConfirmationBroker.add_listener`; listeners run
on the asking thread and must only bridge to their own thread (the Qt
layer does this with a queued signal).
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Callable, Optional

from vyron.core.cancellation import CancellationToken

DEFAULT_CONFIRMATION_TIMEOUT_SECONDS = 120.0
_POLL_SECONDS = 0.02


class ConfirmationOutcome(str, Enum):
    APPROVED = "approved"
    CANCELLED = "cancelled"  # user pressed Cancel in the UI
    TIMED_OUT = "timed_out"  # no answer within the timeout
    STOPPED = "stopped"  # Stop/Abort while waiting

    @property
    def approved(self) -> bool:
        return self is ConfirmationOutcome.APPROVED


@dataclass
class ConfirmationRequest:
    """One pending approval question, shown verbatim to the user."""

    summary: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    created_at: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    timeout_seconds: float = DEFAULT_CONFIRMATION_TIMEOUT_SECONDS
    outcome: Optional[ConfirmationOutcome] = None

    @property
    def pending(self) -> bool:
        return self.outcome is None


# Listener receives (request, phase) where phase is "requested" or
# "resolved". Called on the asking thread for "requested" and on the
# resolving thread for "resolved"; keep listeners non-blocking.
ConfirmationListener = Callable[[ConfirmationRequest, str], None]


class ConfirmationBroker:
    """Thread-safe single-question-at-a-time confirmation gate.

    One active task runs at a time in VYRON, so one pending question is
    enough; a second concurrent request is cancelled honestly rather
    than queued silently behind the first.
    """

    def __init__(
        self,
        default_timeout_seconds: float = DEFAULT_CONFIRMATION_TIMEOUT_SECONDS,
    ) -> None:
        self._default_timeout = default_timeout_seconds
        self._lock = threading.Lock()
        self._pending: Optional[ConfirmationRequest] = None
        self._event = threading.Event()
        self._listeners: list[ConfirmationListener] = []

    # -- UI / test side ------------------------------------------------------

    def add_listener(self, listener: ConfirmationListener) -> Callable[[], None]:
        with self._lock:
            self._listeners.append(listener)

        def unsubscribe() -> None:
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)

        return unsubscribe

    @property
    def pending_request(self) -> Optional[ConfirmationRequest]:
        with self._lock:
            return self._pending

    def resolve(self, approved: bool, request_id: Optional[str] = None) -> bool:
        """Answer the pending question. Returns False if none/stale."""
        with self._lock:
            request = self._pending
            if request is None or not request.pending:
                return False
            if request_id is not None and request_id != request.id:
                return False
            request.outcome = (
                ConfirmationOutcome.APPROVED
                if approved
                else ConfirmationOutcome.CANCELLED
            )
            self._event.set()
        self._notify(request, "resolved")
        return True

    # -- asking side (worker threads) -----------------------------------------

    def request(
        self,
        summary: str,
        *,
        timeout_seconds: Optional[float] = None,
        token: Optional[CancellationToken] = None,
    ) -> ConfirmationOutcome:
        """Ask and block until answered, timed out, or stopped."""
        timeout = (
            self._default_timeout
            if timeout_seconds is None
            else timeout_seconds
        )
        request = ConfirmationRequest(
            summary=summary.strip() or "Confirm this action?",
            timeout_seconds=timeout,
        )
        with self._lock:
            if self._pending is not None and self._pending.pending:
                # Never stack questions: refuse the new one honestly.
                return ConfirmationOutcome.CANCELLED
            self._pending = request
            self._event = threading.Event()
            event = self._event
        self._notify(request, "requested")
        deadline = time.monotonic() + timeout
        try:
            while True:
                if event.wait(_POLL_SECONDS):
                    return request.outcome or ConfirmationOutcome.CANCELLED
                if token is not None and token.is_cancelled:
                    self._finish(request, ConfirmationOutcome.STOPPED)
                    return ConfirmationOutcome.STOPPED
                if time.monotonic() >= deadline:
                    self._finish(request, ConfirmationOutcome.TIMED_OUT)
                    return ConfirmationOutcome.TIMED_OUT
        finally:
            with self._lock:
                if self._pending is request:
                    self._pending = None

    def _finish(
        self, request: ConfirmationRequest, outcome: ConfirmationOutcome
    ) -> None:
        with self._lock:
            if request.pending:
                request.outcome = outcome
        self._notify(request, "resolved")

    def _notify(self, request: ConfirmationRequest, phase: str) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(request, phase)
            except Exception:
                continue  # a broken listener must not break the gate
