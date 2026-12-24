"""Orb widget: communicates session state, not decoration.

Alpha 0.4: after a task finishes the orb keeps showing the outcome
(DONE / ERROR / STOPPED, colour-coded) until the next task starts, so
the result is visible at a glance instead of flashing past.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from vyron.app.theme import THEME
from vyron.core.models import SessionState

_OUTCOME_TEXT = {"done": "DONE", "error": "ERROR", "stopped": "STOPPED"}


class OrbWidget(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = SessionState.STANDBY
        self._outcome: Optional[str] = None
        self.setMinimumSize(THEME.orb_size, THEME.orb_size)
        self.setToolTip("VYRON state: standby")

    @property
    def state(self) -> SessionState:
        return self._state

    @property
    def outcome(self) -> Optional[str]:
        return self._outcome

    def set_state(self, state: SessionState) -> None:
        self._state = state
        if state in (SessionState.THINKING, SessionState.EXECUTING, SessionState.LISTENING):
            self._outcome = None  # new work clears the last outcome
        self.setToolTip(f"VYRON state: {self.display_text.lower()}")
        self.update()

    def set_outcome(self, kind: Optional[str]) -> None:
        """Show a finished task's outcome: 'done', 'error', or 'stopped'."""
        self._outcome = kind if kind in _OUTCOME_TEXT else None
        self.setToolTip(f"VYRON state: {self.display_text.lower()}")
        self.update()

    @property
    def display_text(self) -> str:
        if self._outcome:
            return _OUTCOME_TEXT[self._outcome]
        return self._state.value.upper()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt naming
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._outcome:
            colour = QColor(THEME.orb_outcome_colours[self._outcome])
        else:
            colour = QColor(THEME.orb_colours[self._state])
        side = min(self.width(), self.height()) - 16
        x = (self.width() - side) / 2
        y = (self.height() - side) / 2
        ring = QColor(colour)
        ring.setAlpha(70)
        painter.setPen(QPen(ring, 6))
        painter.setBrush(colour)
        painter.drawEllipse(int(x), int(y), int(side), int(side))
        painter.setPen(QColor(THEME.orb_text))
        painter.drawText(
            self.rect(),
            Qt.AlignmentFlag.AlignCenter,
            self.display_text,
        )
