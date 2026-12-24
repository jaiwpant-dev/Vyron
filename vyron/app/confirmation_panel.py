"""Confirmation panel: Confirm / Cancel for consequential actions.

Shown in the main window whenever the core ConfirmationBroker has a
pending question (for example "Create private GitHub repository
'my-project'?"). The broker asks from a worker thread; this panel is
only ever touched on the GUI thread through a queued Qt signal.
Nothing consequential happens until the user presses Confirm.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, QRect, Qt, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QFrame,
    QSizePolicy,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from vyron.app.theme import THEME
from vyron.core.confirmation import ConfirmationBroker, ConfirmationRequest


class _BrokerBridge(QObject):
    """Bridge broker listener calls (any thread) to the GUI thread."""

    changed = Signal(object, str)  # ConfirmationRequest, phase

    def __init__(self, broker: ConfirmationBroker, parent=None) -> None:
        super().__init__(parent)
        self._unsubscribe = broker.add_listener(self._forward)

    def _forward(self, request: ConfirmationRequest, phase: str) -> None:
        self.changed.emit(request, phase)

    def close(self) -> None:
        self._unsubscribe()


class ConfirmationPanel(QFrame):
    """Exact-action summary plus Confirm / Cancel buttons."""

    def __init__(self, broker: ConfirmationBroker, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("confirmationPanel")
        self._broker = broker
        self._request_id: str | None = None

        title = QLabel("CONFIRMATION REQUIRED")
        title.setObjectName("sectionTitle")
        self._summary = QLabel("")
        self._summary.setObjectName("confirmationSummary")
        self._summary.setWordWrap(True)
        # Multi-line summaries must claim their full height when the
        # panel appears; never let the layout squeeze the text.
        self._summary.setSizePolicy(
            QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.MinimumExpanding,
        )
        hint = QLabel(
            "Nothing will happen until you press Confirm. "
            "Cancel, Stop, or waiting too long cancels safely."
        )
        hint.setObjectName("confirmationHint")
        hint.setWordWrap(True)

        self.confirm_button = QPushButton("Confirm")
        self.confirm_button.setObjectName("confirmButton")
        self.confirm_button.setFixedHeight(THEME.button_height)
        self.confirm_button.setMinimumWidth(THEME.button_min_width)
        self.confirm_button.clicked.connect(lambda: self._resolve(True))
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setObjectName("cancelButton")
        self.cancel_button.setFixedHeight(THEME.button_height)
        self.cancel_button.setMinimumWidth(THEME.button_min_width)
        self.cancel_button.clicked.connect(lambda: self._resolve(False))

        buttons = QHBoxLayout()
        buttons.setSpacing(THEME.spacing_sm)
        buttons.addStretch(1)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.confirm_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(
            THEME.spacing_lg, THEME.spacing_md,
            THEME.spacing_lg, THEME.spacing_md,
        )
        layout.setSpacing(THEME.spacing_sm)
        layout.addWidget(title)
        layout.addWidget(self._summary)
        layout.addWidget(hint)
        layout.addLayout(buttons)

        self._bridge = _BrokerBridge(broker, self)
        self._bridge.changed.connect(self._on_broker_change)
        self.setVisible(False)
        pending = broker.pending_request
        if pending is not None:
            self._show_request(pending)

    # -- broker events (GUI thread, via queued signal) ---------------------

    def _on_broker_change(
        self, request: ConfirmationRequest, phase: str
    ) -> None:
        if phase == "requested":
            self._show_request(request)
        elif phase == "resolved" and request.id == self._request_id:
            self._hide()

    def _show_request(self, request: ConfirmationRequest) -> None:
        self._request_id = request.id
        self._summary.setText(request.summary)
        self.setVisible(True)
        # The exact action text must never clip: claim the measured
        # height for this summary so other panels shrink instead.
        width = max(self.width() - 2 * THEME.spacing_lg, 240)
        height = QFontMetrics(self._summary.font()).boundingRect(
            QRect(0, 0, width, 10000),
            Qt.TextFlag.TextWordWrap,
            request.summary,
        ).height()
        self._summary.setMinimumHeight(height)
        self._summary.updateGeometry()
        self.updateGeometry()
        # Hard floor for the whole panel: the layout must shrink the
        # Response panel, never squeeze this panel's text.
        self.setMinimumHeight(self.minimumSizeHint().height())
        parent = self.parentWidget()
        if parent is not None and parent.layout() is not None:
            parent.layout().activate()
        self.confirm_button.setFocus()

    def _hide(self) -> None:
        self._request_id = None
        self._summary.setText("")
        self._summary.setMinimumHeight(0)
        self.setMinimumHeight(0)
        self.setVisible(False)

    # -- actions -------------------------------------------------------------

    def _resolve(self, approved: bool) -> None:
        # Resolve first; the broker's resolved event hides the panel.
        # Hide immediately too so double-clicks cannot re-answer.
        request_id = self._request_id
        self._hide()
        self._broker.resolve(approved, request_id=request_id)

    @property
    def summary_text(self) -> str:
        return self._summary.text()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt naming
        self._bridge.close()
        super().closeEvent(event)
