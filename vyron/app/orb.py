"""Orb widget: communicates session state, not decoration."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from vyron.app.theme import THEME
from vyron.core.models import SessionState


class OrbWidget(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = SessionState.STANDBY
        self.setMinimumSize(THEME.orb_size, THEME.orb_size)
        self.setToolTip("VYRON state: standby")

    @property
    def state(self) -> SessionState:
        return self._state

    def set_state(self, state: SessionState) -> None:
        self._state = state
        self.setToolTip(f"VYRON state: {state.value}")
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt naming
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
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
            self._state.value.upper(),
        )
