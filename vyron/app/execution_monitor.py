"""Execution Monitor: request, plan steps, progress, Stop/Abort.

Alpha 0.4 upgrade: current request, live step states with plain labels,
active tool, elapsed time, step progress, and prominent Stop/Abort
buttons that are enabled only while a task is running. All wording is
plain language ("Done — checked", never "verification: verified").

The monitor is a view over core state. Closing or collapsing it never
stops a running task; the task and the monitor view are separate.
"""

from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from vyron.app.view_models import (
    format_step,
    format_task_header,
    monitor_meta_text,
    outcome_label,
)
from vyron.core.engine import VyronEngine
from vyron.core.models import Task


class ExecutionMonitor(QWidget):
    def __init__(self, engine: VyronEngine, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._engine = engine
        self._task: Task | None = None

        title = QLabel("EXECUTION MONITOR")
        title.setObjectName("sectionTitle")
        self._toggle = QPushButton("Hide")
        self._toggle.setObjectName("collapseToggle")
        self._toggle.clicked.connect(self._toggle_body)

        header_row = QHBoxLayout()
        header_row.addWidget(title)
        header_row.addStretch(1)
        header_row.addWidget(self._toggle)

        self._header = QLabel("No task yet. Type a command to begin.")
        self._header.setObjectName("monitorRequest")
        self._header.setWordWrap(True)
        self._meta = QLabel("")
        self._meta.setObjectName("monitorMeta")
        self._steps = QListWidget()
        self._steps.setObjectName("monitorSteps")
        self._steps.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self._steps.setMaximumHeight(160)
        self._result = QLabel("")
        self._result.setObjectName("monitorResult")
        self._result.setWordWrap(True)

        self.stop_button = QPushButton("■  Stop")
        self.stop_button.setObjectName("stopButton")
        self.abort_button = QPushButton("✕  Abort")
        self.abort_button.setObjectName("abortButton")
        self.stop_button.setToolTip(
            "Interrupt the current step and speech, then return to standby."
        )
        self.abort_button.setToolTip(
            "Cancel all remaining steps; completed steps stay completed."
        )
        self.stop_button.clicked.connect(lambda: self._engine.stop())
        self.abort_button.clicked.connect(lambda: self._engine.abort())
        self.stop_button.setEnabled(False)
        self.abort_button.setEnabled(False)

        buttons = QHBoxLayout()
        buttons.addWidget(self.stop_button)
        buttons.addWidget(self.abort_button)

        self._body = QWidget()
        body_layout = QVBoxLayout(self._body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.addWidget(self._header)
        body_layout.addWidget(self._meta)
        body_layout.addWidget(self._steps)
        body_layout.addWidget(self._result)
        body_layout.addLayout(buttons)

        layout = QVBoxLayout(self)
        layout.addLayout(header_row)
        layout.addWidget(self._body)

        # Elapsed time ticks while a task runs; refresh is view-only.
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.refresh)

    # -- view state ----------------------------------------------------------

    def _toggle_body(self) -> None:
        """Collapse/expand the monitor. Never affects the running task."""
        visible = not self._body.isVisible()
        self._body.setVisible(visible)
        self._toggle.setText("Hide" if visible else "Show")

    @property
    def body_visible(self) -> bool:
        return self._body.isVisible()

    def show_task(self, task: Task) -> None:
        self._task = task
        self.refresh()

    def refresh(self) -> None:
        task = self._task
        if task is None:
            return
        self._header.setText(format_task_header(task))
        self._meta.setText(monitor_meta_text(task))
        self._steps.clear()
        for step in task.plan_steps:
            self._steps.addItem(format_step(step))
        self._result.setText(
            outcome_label(task) if task.status.is_terminal else ""
        )
        running = not task.status.is_terminal
        self.stop_button.setEnabled(running)
        self.abort_button.setEnabled(running)
        if running and not self._timer.isActive():
            self._timer.start()
        elif not running and self._timer.isActive():
            self._timer.stop()

    # -- inspection helpers (tests) ------------------------------------------

    def step_texts(self) -> list[str]:
        return [self._steps.item(i).text() for i in range(self._steps.count())]

    @property
    def header_text(self) -> str:
        return self._header.text()

    @property
    def meta_text(self) -> str:
        return self._meta.text()

    @property
    def result_text(self) -> str:
        return self._result.text()
