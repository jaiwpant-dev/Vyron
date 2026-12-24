"""Execution Monitor: plan steps, active tool, verification, Stop/Abort.

The monitor is a view over core state. Closing or collapsing it never
stops a running task; the task and the monitor view are separate.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from vyron.app.view_models import format_step, format_task_header
from vyron.core.engine import VyronEngine
from vyron.core.models import Task


class ExecutionMonitor(QWidget):
    def __init__(self, engine: VyronEngine, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._engine = engine
        self._task: Task | None = None

        self._header = QLabel("No task yet. Type a command to begin.")
        self._header.setWordWrap(True)
        self._steps = QListWidget()
        self._result = QLabel("")
        self._result.setWordWrap(True)

        self.stop_button = QPushButton("Stop")
        self.abort_button = QPushButton("Abort")
        self.stop_button.setToolTip(
            "Interrupt the current step and speech, then return to standby."
        )
        self.abort_button.setToolTip(
            "Cancel all remaining steps; completed steps stay completed."
        )
        self.stop_button.clicked.connect(lambda: self._engine.stop())
        self.abort_button.clicked.connect(lambda: self._engine.abort())

        buttons = QHBoxLayout()
        buttons.addWidget(self.stop_button)
        buttons.addWidget(self.abort_button)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<b>Execution Monitor</b>"))
        layout.addWidget(self._header)
        layout.addWidget(self._steps)
        layout.addWidget(self._result)
        layout.addLayout(buttons)

    def show_task(self, task: Task) -> None:
        self._task = task
        self.refresh()

    def refresh(self) -> None:
        task = self._task
        if task is None:
            return
        self._header.setText(format_task_header(task))
        self._steps.clear()
        for step in task.plan_steps:
            self._steps.addItem(format_step(step))
        if task.result_summary:
            self._result.setText(
                f"Result: {task.result_summary} "
                f"(verification: {task.verification_result.value})"
            )
        running = not task.status.is_terminal
        self.stop_button.setEnabled(running)
        self.abort_button.setEnabled(running)
