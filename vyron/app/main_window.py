"""Main dashboard window.

Alpha 0.4 layout: the Response panel (VYRON's latest reply in plain
language) is the primary surface, the Execution Monitor below it shows
live plan progress with Stop/Abort, and the Activity log is secondary
and collapsed by default. Everything renders from the core event
stream; the UI never blocks on tool execution.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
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
from vyron.app.response_panel import ResponsePanel
from vyron.app.view_models import outcome_kind, outcome_label, session_state_label
from vyron.core.engine import VyronEngine
from vyron.core.events import Event, EventType
from vyron.core.models import PlanStep, SessionState, Task

_TERMINAL_EVENTS = {
    EventType.TASK_COMPLETED,
    EventType.TASK_FAILED,
    EventType.TASK_STOPPED,
    EventType.TASK_ABORTED,
}


class MainWindow(QMainWindow):
    def __init__(self, engine: VyronEngine) -> None:
        super().__init__()
        self._engine = engine
        self._current_task_id: str | None = None
        self.setWindowTitle(f"VYRON {__version__}")
        self.resize(960, 640)

        self.orb = OrbWidget()
        self._state_label = QLabel("Standby")
        self._state_label.setObjectName("stateLabel")
        self._state_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.input = QLineEdit()
        self.input.setPlaceholderText(
            "Type a command: help, status, calculator kholo, mujhe kuch likhna hai"
        )
        self.input.returnPressed.connect(self._submit)
        send = QPushButton("Send")
        send.clicked.connect(self._submit)
        floating_button = QPushButton("Floating assistant")
        floating_button.clicked.connect(self._toggle_floating)

        self.response = ResponsePanel()
        self.monitor = ExecutionMonitor(engine)

        # Activity log: secondary detail, collapsed by default.
        self._log = QListWidget()
        self._log.setObjectName("activityLog")
        self._log.setMaximumHeight(140)
        self._log.setVisible(False)
        self._log_toggle = QPushButton("Activity log  ▸")
        self._log_toggle.setObjectName("collapseToggle")
        self._log_toggle.clicked.connect(self._toggle_log)

        left = QVBoxLayout()
        left.addWidget(self.orb)
        left.addWidget(self._state_label)
        left.addWidget(floating_button)
        left.addStretch(1)

        command_row = QHBoxLayout()
        command_row.addWidget(self.input, stretch=1)
        command_row.addWidget(send)

        right = QVBoxLayout()
        right.addLayout(command_row)
        right.addWidget(self.response, stretch=1)
        right.addWidget(self.monitor)
        right.addWidget(self._log_toggle)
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
        self.input.setFocus()

    # -- actions -----------------------------------------------------------

    def _submit(self) -> None:
        text = self.input.text().strip()
        if not text:
            return
        self.input.clear()
        task = self._engine.submit(text, confirm=self._confirm)
        self._current_task_id = task.id
        self.response.show_task(task)
        self.monitor.show_task(task)

    def _confirm(self, task: Task, step: PlanStep) -> bool:
        """Confirmation dialog for Tier 2/3 steps.

        Note: called from the task-runner thread. No built-in tool needs
        confirmation yet; before the first Tier 2 tool ships this must
        move to a queued GUI-thread dialog.
        """
        return False

    def _toggle_floating(self) -> None:
        self._floating.setVisible(not self._floating.isVisible())

    def _toggle_log(self) -> None:
        visible = not self._log.isVisible()
        self._log.setVisible(visible)
        self._log_toggle.setText(
            "Activity log  ▾" if visible else "Activity log  ▸"
        )

    # -- events --------------------------------------------------------------

    def _on_event(self, event: Event) -> None:
        if event.type is EventType.SESSION_STATE_CHANGED and event.session_state:
            self._apply_session_state(event.session_state)
            return
        if event.message:
            self._log.addItem(event.message)
            self._log.scrollToBottom()
        if event.type is EventType.TASK_CREATED and event.task_id:
            self._current_task_id = event.task_id
        if event.task_id and event.task_id == self._current_task_id:
            task = self._engine.get_task(event.task_id)
            if task is not None:
                self.response.show_task(task)
                self.monitor.show_task(task)
                if event.type in _TERMINAL_EVENTS:
                    self._apply_outcome(task)

    def _apply_session_state(self, state: SessionState) -> None:
        self.orb.set_state(state)
        self._floating.set_state(state)
        # After a task finishes the label keeps showing its outcome
        # (Done/Error/Stopped) until new work starts; the transient
        # reporting/standby states must not wipe it instantly.
        if state in (
            SessionState.THINKING,
            SessionState.EXECUTING,
            SessionState.LISTENING,
        ):
            self._state_label.setText(session_state_label(state))
        elif self.orb.outcome is None:
            self._state_label.setText(session_state_label(state))

    def _apply_outcome(self, task: Task) -> None:
        kind = outcome_kind(task)
        self.orb.set_outcome(kind)
        self._floating.set_outcome(kind)
        self._state_label.setText(outcome_label(task))

    # -- inspection helpers (tests) ------------------------------------------

    @property
    def state_label_text(self) -> str:
        return self._state_label.text()

    def log_texts(self) -> list[str]:
        return [self._log.item(i).text() for i in range(self._log.count())]

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt naming
        self._adapter.close()
        self._floating.close()
        super().closeEvent(event)
