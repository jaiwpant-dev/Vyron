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
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from vyron.app.theme import THEME
from vyron.app.view_models import (
    format_step,
    format_task_header,
    monitor_meta_text,
    outcome_label,
)
from vyron.core.engine import VyronEngine
from vyron.core.models import Task


class ExecutionMonitor(QFrame):
    def __init__(self, engine: VyronEngine, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("monitorPanel")
        self._engine = engine
        self._task: Task | None = None

        title = QLabel("EXECUTION")
        title.setObjectName("sectionTitle")
        self._toggle = QPushButton("Hide")
        self._toggle.setObjectName("collapseToggle")
        self._toggle.setFixedHeight(24)
        self._toggle.clicked.connect(self._toggle_body)

        self._header = QLabel("No task yet. Type a command to begin.")
        self._header.setObjectName("monitorRequest")
        self._header.setWordWrap(True)
        self._meta = QLabel("")
        self._meta.setObjectName("monitorMeta")
        self._steps = QListWidget()
        self._steps.setObjectName("monitorSteps")
        self._steps.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self._steps.setMinimumHeight(160)
        self._result = QLabel("")
        self._result.setObjectName("monitorResult")
        self._result.setWordWrap(True)
        # Verification is reported separately from execution.
        self.verification_label = QLabel("Verification: not run yet")
        self.verification_label.setObjectName("verificationLabel")
        self.verification_label.setWordWrap(True)
        self._historical = False

        self.stop_button = QPushButton("Stop")
        self.stop_button.setFixedHeight(THEME.button_height_small)
        self.stop_button.setMinimumWidth(72)
        self.stop_button.setObjectName("stopButton")
        self.abort_button = QPushButton("Abort")
        self.abort_button.setFixedHeight(THEME.button_height_small)
        self.abort_button.setMinimumWidth(72)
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

        # Stop/Abort live in the monitor header row: always reachable
        # (even when the body is collapsed) without a tall button slab.
        header_row = QHBoxLayout()
        header_row.setSpacing(THEME.spacing_sm)
        header_row.addWidget(title)
        header_row.addStretch(1)
        header_row.addWidget(self._toggle)
        # Stop/Abort on their own row (Alpha 0.14): in the narrow
        # Process panel they clipped the title when sharing its row.
        buttons_row = QHBoxLayout()
        buttons_row.setSpacing(THEME.spacing_sm)
        buttons_row.addWidget(self.stop_button, stretch=1)
        buttons_row.addWidget(self.abort_button, stretch=1)

        # Empty detail rows stay hidden so the idle monitor is compact
        # instead of a tall empty box (view-only; task state unchanged).
        self._meta.setVisible(False)
        self._steps.setVisible(False)
        self._result.setVisible(False)

        self._body = QWidget()
        self._body.setObjectName("monitorBody")
        body_layout = QVBoxLayout(self._body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(THEME.spacing_sm)
        body_layout.addWidget(self._header)
        body_layout.addWidget(self._meta)
        body_layout.addWidget(self._steps, stretch=1)
        body_layout.addWidget(self.verification_label)
        body_layout.addWidget(self._result)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(
            THEME.spacing_lg, THEME.spacing_md,
            THEME.spacing_lg, THEME.spacing_md,
        )
        layout.setSpacing(THEME.spacing_sm)
        layout.addLayout(header_row)
        layout.addLayout(buttons_row)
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
        self._historical = False
        self.refresh()

    def show_task_record(self, record: dict) -> None:
        """Render a stored task (Tasks page detail) truthfully."""
        self._task = None
        self._historical = True
        self._timer.stop()
        self._header.setText(
            f"\u201c{record.get('original_request', '')}\u201d"
        )
        status = str(record.get("status", "")).replace("_", " ")
        self._meta.setText(
            f"Status: {status}  \u2022  Created: "
            f"{str(record.get('created_at', ''))[:19].replace('T', ' ')}"
            f"  \u2022  Updated: "
            f"{str(record.get('updated_at', ''))[:19].replace('T', ' ')}"
        )
        self._meta.setVisible(True)
        self._steps.clear()
        icons = {"completed": "\u2713", "running": "\u25b6",
                 "failed": "\u2715", "skipped": "\u2013",
                 "pending": "\u25cb"}
        for index, step in enumerate(record.get("plan_steps", []), 1):
            state = str(step.get("status", "pending"))
            line = (
                f"{icons.get(state, chr(9675))}  {index}. "
                f"{step.get('description', '')} — {state}"
            )
            if state == "running":
                line += f"  (tool: {step.get('tool_name', '')})"
            if step.get("error"):
                line += f" — {step['error']}"
            self._steps.addItem(line)
        if not record.get("plan_steps"):
            self._steps.addItem("No plan steps were recorded.")
        self._steps.setVisible(True)
        verification = str(
            record.get("verification_result", "not_applicable")
        ).replace("_", " ")
        self.verification_label.setText(
            f"Verification (separate from execution): {verification}"
        )
        summary = str(record.get("result_summary", "")).strip()
        self._result.setText(summary)
        self._result.setVisible(bool(summary))
        # Historical tasks cannot be stopped; controls stay honest.
        self.stop_button.setEnabled(False)
        self.abort_button.setEnabled(False)

    def refresh(self) -> None:
        task = self._task
        if task is None:
            return
        self._header.setText(format_task_header(task))
        meta = monitor_meta_text(task)
        self._meta.setText(meta)
        self._meta.setVisible(bool(meta))
        self._steps.clear()
        for step in task.plan_steps:
            self._steps.addItem(format_step(step))
        self._steps.setVisible(bool(task.plan_steps))
        from vyron.app.view_models import verification_label

        self.verification_label.setText(
            "Verification (separate from execution): "
            + verification_label(task.verification_result)
        )
        result = outcome_label(task) if task.status.is_terminal else ""
        self._result.setText(result)
        self._result.setVisible(bool(result))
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
