"""Orb widget: VYRON's living state indicator.

Alpha 0.10.2: a hero-sized glowing orb - layered rings, tick arc,
radial-gradient core, and a gentle pulse while VYRON is listening,
thinking, or executing. Standby is quiet slate, active states use the
one teal accent, and a finished task keeps its semantic outcome
colour (done / error / stopped) until the next task starts. The state
is always also shown as text, so colour is never the only signal.
"""

from __future__ import annotations

import math
from typing import Optional

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget

from vyron.app.theme import THEME
from vyron.core.models import SessionState

_OUTCOME_TEXT = {"done": "DONE", "error": "ERROR", "stopped": "STOPPED"}
_ACTIVE = (
    SessionState.WAITING_FOR_WAKE_WORD,
    SessionState.LISTENING,
    SessionState.THINKING,
    SessionState.EXECUTING,
)


class OrbWidget(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = SessionState.STANDBY
        self._outcome: Optional[str] = None
        self._phase = 0.0
        self.setFixedSize(THEME.orb_size, THEME.orb_size)
        self.setToolTip("VYRON state: standby")
        self._pulse = QTimer(self)
        self._pulse.setInterval(60)
        self._pulse.timeout.connect(self._tick)

    @property
    def state(self) -> SessionState:
        return self._state

    @property
    def outcome(self) -> Optional[str]:
        return self._outcome

    def set_state(self, state: SessionState) -> None:
        self._state = state
        if state in _ACTIVE:
            self._outcome = None  # new work clears the last outcome
            if not self._pulse.isActive():
                self._pulse.start()
        elif self._pulse.isActive():
            self._pulse.stop()
        self.setToolTip(f"VYRON state: {self.display_text.lower()}")
        self.update()

    def set_outcome(self, kind: Optional[str]) -> None:
        """Show a finished task's outcome: 'done', 'error', or 'stopped'."""
        self._outcome = kind if kind in _OUTCOME_TEXT else None
        if self._pulse.isActive():
            self._pulse.stop()
        self.setToolTip(f"VYRON state: {self.display_text.lower()}")
        self.update()

    @property
    def display_text(self) -> str:
        if self._outcome:
            return _OUTCOME_TEXT[self._outcome]
        return self._state.value.upper()

    def _tick(self) -> None:
        self._phase = (self._phase + 0.12) % (2 * math.pi)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt naming
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._outcome:
            colour = QColor(THEME.orb_outcome_colours[self._outcome])
        else:
            colour = QColor(THEME.orb_colours[self._state])
        side = min(self.width(), self.height())
        centre = side / 2.0
        # Waiting-for-wake-word breathes slowly and shallowly so it
        # never looks like a stuck spinner (Alpha 0.11.1); thinking
        # (transcribing) pulses fastest.
        if self._state is SessionState.WAITING_FOR_WAKE_WORD:
            pulse = 0.35 + 0.15 * math.sin(self._phase * 0.4)
        elif self._state in _ACTIVE:
            pulse = 0.5 + 0.5 * math.sin(self._phase)
        else:
            pulse = 0.35

        # Ambient glow halo.
        halo = QRadialGradient(centre, centre, centre)
        glow = QColor(colour); glow.setAlpha(int(46 + 40 * pulse))
        halo.setColorAt(0.55, glow)
        clear = QColor(colour); clear.setAlpha(0)
        halo.setColorAt(1.0, clear)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(QRectF(0, 0, side, side))

        # Concentric rings.
        for frac, alpha, width in ((0.94, 60, 1.5), (0.82, 110, 2.0), (0.68, 200, 2.5)):
            ring = QColor(colour); ring.setAlpha(alpha)
            painter.setPen(QPen(ring, width))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            r = centre * frac
            painter.drawEllipse(QRectF(centre - r, centre - r, 2 * r, 2 * r))

        # Tick arc around the outer ring (rotates slowly while active).
        tick_colour = QColor(colour); tick_colour.setAlpha(150)
        painter.setPen(QPen(tick_colour, 2))
        r_out, r_in = centre * 0.99, centre * 0.93
        spin = {
            SessionState.WAITING_FOR_WAKE_WORD: 0.04,
            SessionState.LISTENING: 0.15,
            SessionState.THINKING: 0.45,
            SessionState.EXECUTING: 0.25,
        }.get(self._state, 0.0)
        offset = self._phase * spin
        for i in range(36):
            if i % 3 == 2:
                continue
            a = offset + i * (2 * math.pi / 36)
            painter.drawLine(
                int(centre + r_in * math.cos(a)), int(centre + r_in * math.sin(a)),
                int(centre + r_out * math.cos(a)), int(centre + r_out * math.sin(a)),
            )

        # Gradient core.
        core_r = centre * 0.52
        core = QRadialGradient(centre - core_r * 0.35, centre - core_r * 0.35, core_r * 1.6)
        bright = QColor(colour); bright.setAlpha(235)
        core.setColorAt(0.0, bright)
        core.setColorAt(0.45, QColor(THEME.orb_core))
        core.setColorAt(1.0, QColor("#0a1426"))
        painter.setPen(QPen(colour, 1.5))
        painter.setBrush(core)
        painter.drawEllipse(QRectF(centre - core_r, centre - core_r, 2 * core_r, 2 * core_r))

        # Bright centre point.
        dot = max(6.0, side * 0.045 + 3 * pulse)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#eafffa"))
        painter.drawEllipse(QRectF(centre - dot / 2, centre - dot / 2, dot, dot))
