"""Orb widget: communicates session state, not decoration.

Alpha 0.10: a clean glowing ring indicator. Standby is quiet slate,
active states use the one teal accent, and a finished task keeps its
semantic outcome colour (done / error / stopped) until the next task
starts. The state itself is always also shown as text next to the orb,
so colour is never the only signal.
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
        self.setFixedSize(THEME.orb_size, THEME.orb_size)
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
        side = min(self.width(), self.height())
        centre = side / 2

        # Soft outer glow: two translucent rings, subtle not flashy.
        for inset, alpha in ((2, 28), (5, 52)):
            glow = QColor(colour)
            glow.setAlpha(alpha)
            painter.setPen(QPen(glow, 3))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(
                inset, inset, side - 2 * inset, side - 2 * inset
            )

        # Dark core disc with a crisp coloured ring.
        core_inset = 9
        painter.setPen(QPen(colour, 2))
        painter.setBrush(QColor(THEME.orb_core))
        painter.drawEllipse(
            core_inset,
            core_inset,
            side - 2 * core_inset,
            side - 2 * core_inset,
        )

        # Centre dot in the state colour.
        dot = max(8, side // 6)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(colour)
        painter.drawEllipse(
            int(centre - dot / 2), int(centre - dot / 2), dot, dot
        )
