"""Main dashboard window."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from vyron import __version__
from vyron.app.execution_monitor import ExecutionMonitor
from vyron.app.floating_widget import FloatingWidget
from vyron.app.orb import OrbWidget
from vyron.app.qt_adapter import QtEventAdapter
from vyron.core.engine import VyronEngine
from vyron.core.events import Event, EventType
from vyron.core.models import PlanStep, Task


class MainWindow(QMainWindow):
    def __init__(self, engine: VyronEngine) -> None:
        super().__init__()
        self._engine = engine
        self.setWindowTitle(f"VYRON {__version__}")
        self.resize(880, 560)

        self.orb = OrbWidget()
        self._state_label = QLabel("Standby")
        self.input = QLineEdit()
        self.input.setPlaceholderText(
            "Type a command: help, status, open calculator, notepad kholo"
        )
        self.input.returnPressed.connect(self._submit)
        send = QPushButton("Send")
        send.clicked.connect(self._submit)
        floating_button = QPushButton("Floating assistant")
        floating_button.clicked.connect(self._toggle_floating)

        self.monitor = ExecutionMonitor(engine)
        self._log = QListWidget()

        left = QVBoxLayout()
        left.addWidget(self.orb)
        left.addWidget(self._state_label)
        left.addWidget(floating_button)
        left.addStretch(1)

        command_row = QHBoxLayout()
        command_row.addWidget(self.input)
        command_row.addWidget(send)

        right = QVBoxLayout()
        right.addLayout(command_row)
        right.addWidget(self.monitor)
        right.addWidget(QLabel("<b>Activity</b>"))
        right.addWidget(self._log)

        root = QHBoxLayout()
        root.addLayout(left)
        root.addLayout(right, stretch=1)
        container = QWidget()
        container.setLayout(root)
        self.setCentralWidget(container)

        self._floating = FloatingWidget(engine)
        self._adapter = QtEventAdapter(engine, self)
        self._adapter.event_received.connect(self._on_event)

    # -- actions -----------------------------------------------------------

    def _submit(self) -> None:
        text = self.input.text().strip()
        if not text:
            return
        self.input.clear()
        task = self._engine.submit(text, confirm=self._confirm)
        self.monitor.show_task(task)

    def _confirm(self, task: Task, step: PlanStep) -> bool:
        """Confirmation dialog for Tier 2/3 steps.

        Note: called from the task-runner thread in Alpha 0.2. No built-in
        tool needs confirmation yet; before the first Tier 2 tool ships
        (Alpha 0.4) this must move to a queued GUI-thread dialog.
        """
        return False

    def _toggle_floating(self) -> None:
        self._floating.setVisible(not self._floating.isVisible())

    # -- events --------------------------------------------------------------

    def _on_event(self, event: Event) -> None:
        if event.type is EventType.SESSION_STATE_CHANGED and event.session_state:
            self.orb.set_state(event.session_state)
            self._floating.set_state(event.session_state)
            self._state_label.setText(event.session_state.value.capitalize())
            return
        if event.message:
            self._log.addItem(f"{event.type.value}: {event.message}")
            self._log.scrollToBottom()
        if event.task_id:
            task = self._engine.get_task(event.task_id)
            if task is not None:
                self.monitor.show_task(task)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt naming
        self._adapter.close()
        self._floating.close()
        super().closeEvent(event)
