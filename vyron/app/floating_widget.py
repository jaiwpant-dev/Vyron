"""Floating assistant: compact always-available surface.

Shares the same engine, task state, and event stream as the dashboard.
Alpha 0.4: shows the plain state/outcome label under the orb as well.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from vyron.app.orb import OrbWidget
from vyron.app.theme import THEME
from vyron.app.view_models import session_state_label
from vyron.core.engine import VyronEngine
from vyron.core.models import SessionState

_OUTCOME_LABELS = {"done": "Done", "error": "Error", "stopped": "Stopped"}


class FloatingWidget(QWidget):
    def __init__(self, engine: VyronEngine, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._engine = engine
        self.setWindowTitle("VYRON")
        self.setWindowFlags(
            Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
        )
        self.setMinimumSize(340, 176)
        self.resize(360, 192)
        self.orb = OrbWidget()
        self.orb.setFixedSize(THEME.orb_size_compact, THEME.orb_size_compact)
        self._state_label = QLabel("Standby")
        self._state_label.setObjectName("stateLabel")
        self._state_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._state_label.setFixedHeight(28)
        self.input = QLineEdit()
        self.input.setPlaceholderText("Type a command…")
        self.input.setFixedHeight(THEME.button_height)
        self.input.returnPressed.connect(self._submit)
        send = QPushButton("Send")
        send.setObjectName("sendButton")
        send.setFixedHeight(THEME.button_height)
        send.clicked.connect(self._submit)
        stop = QPushButton("Stop")
        stop.setObjectName("stopButton")
        stop.setFixedHeight(THEME.button_height)
        self.stop_button = stop
        stop.clicked.connect(lambda: self._engine.stop())

        row = QHBoxLayout()
        row.setSpacing(THEME.spacing_sm)
        row.addWidget(self.input, stretch=1)
        row.addWidget(send)
        row.addWidget(stop)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(
            THEME.spacing_lg, THEME.spacing_md,
            THEME.spacing_lg, THEME.spacing_md,
        )
        layout.setSpacing(THEME.spacing_sm)
        layout.addWidget(self.orb, alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self._state_label, alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(1)
        layout.addLayout(row)

    def set_state(self, state: SessionState) -> None:
        self.orb.set_state(state)
        if state in (
            SessionState.THINKING,
            SessionState.EXECUTING,
            SessionState.LISTENING,
            SessionState.WAITING_FOR_WAKE_WORD,
        ) or self.orb.outcome is None:
            self._state_label.setText(session_state_label(state))

    def set_outcome(self, kind: Optional[str]) -> None:
        self.orb.set_outcome(kind)
        if kind in _OUTCOME_LABELS:
            self._state_label.setText(_OUTCOME_LABELS[kind])

    def _submit(self) -> None:
        text = self.input.text().strip()
        if text:
            self.input.clear()
            try:
                self._engine.submit(text)
            except Exception:
                self._state_label.setText("Error — try again")
