"""Stop / Abort cancellation tokens.

Semantics (architecture doc section 6.5):

- STOP: interrupt speech and the currently running step if it is
  cancellable; the task ends as ``stopped``. A non-cancellable step is
  allowed to finish or time out - Stop never pretends to reverse it.
- ABORT: cancel all remaining/pending steps; no new step starts. The
  currently running step is allowed to finish, already-completed steps stay
  completed and are reported as partial effects; the task ends ``aborted``.
"""

from __future__ import annotations

import threading
from enum import Enum
from typing import Optional


class CancelKind(str, Enum):
    STOP = "stop"
    ABORT = "abort"


class CancellationToken:
    """Cooperative cancellation signal shared by runner and tools."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._kind: Optional[CancelKind] = None
        self._lock = threading.Lock()

    def request(self, kind: CancelKind) -> None:
        with self._lock:
            # STOP is stronger than ABORT and wins if both are requested.
            if self._kind is CancelKind.STOP:
                return
            self._kind = kind
            self._event.set()

    @property
    def kind(self) -> Optional[CancelKind]:
        return self._kind

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    @property
    def stop_requested(self) -> bool:
        return self._kind is CancelKind.STOP

    @property
    def abort_requested(self) -> bool:
        return self._kind is CancelKind.ABORT

    def wait(self, timeout: Optional[float] = None) -> bool:
        """Wait until cancellation is requested. Returns True if cancelled."""
        return self._event.wait(timeout)
