"""Bridge core events to Qt signals.

Core events are published from worker threads. Emitting a Qt signal here
delivers it to GUI-thread slots through Qt's queued connection, so the UI
never blocks and is never touched from a worker thread directly.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from vyron.core.engine import VyronEngine
from vyron.core.events import Event


class QtEventAdapter(QObject):
    event_received = Signal(object)  # vyron.core.events.Event

    def __init__(self, engine: VyronEngine, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._engine = engine
        self._unsubscribe = engine.bus.subscribe(self._forward)

    def _forward(self, event: Event) -> None:
        self.event_received.emit(event)

    def close(self) -> None:
        self._unsubscribe()
