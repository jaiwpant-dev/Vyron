"""Response panel: VYRON's latest reply, front and centre (Alpha 0.4).

Before Alpha 0.4 the actual answer (help text, status, refusal reason)
was buried in the Activity log and the user mainly saw raw core wording
such as "verification: verified". This panel is now the primary surface:
a plain-language headline ("Done — checked", "Failed", "Stopped", …)
plus the full reply in readable, selectable text. It renders only from
core task state via ``vyron.app.view_models``.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QPlainTextEdit,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from vyron.app.theme import THEME
from vyron.app.view_models import response_body, response_headline
from vyron.core.models import Task

WELCOME_HEADLINE = "Ready"
WELCOME_BODY = (
    "Press Speak and say a command, turn on the wake word and say "
    "'hey VYRON', or type above - for example 'help', 'status', "
    "'calculator kholo', "
    "or a free-form request such as 'mujhe kuch likhna hai'. My "
    "latest reply will appear here, and I will speak a short summary "
    "unless voice replies are muted."
)


class ResponsePanel(QFrame):
    """Prominent latest-reply area for the main window."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("responsePanel")
        # Primary surface takes leftover space and gives it back first
        # (e.g. when the confirmation panel appears) instead of
        # forcing other panels to squeeze or overlap.
        self.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding
        )

        title = QLabel("LATEST REPLY")
        title.setObjectName("sectionTitle")

        self.headline_label = QLabel(WELCOME_HEADLINE)
        self.headline_label.setObjectName("responseHeadline")
        self.headline_label.setWordWrap(True)

        self.body_edit = QPlainTextEdit()
        self.body_edit.setObjectName("responseBody")
        self.body_edit.setReadOnly(True)
        self.body_edit.setPlainText(WELCOME_BODY)
        self.body_edit.setMinimumHeight(32)  # may shrink when the
        # confirmation panel needs the room; the text scrolls

        layout = QVBoxLayout(self)
        layout.setContentsMargins(
            THEME.spacing_lg, THEME.spacing_md,
            THEME.spacing_lg, THEME.spacing_md,
        )
        layout.setSpacing(THEME.spacing_sm)
        layout.addWidget(title)
        layout.addWidget(self.headline_label)
        layout.addWidget(self.body_edit, stretch=1)

    # -- updates -----------------------------------------------------------

    def show_message(self, headline: str, body: str = "") -> None:
        self.headline_label.setText(headline)
        self.body_edit.setPlainText(body)

    def show_task(self, task: Task) -> None:
        """Render the latest task: plain outcome + actual reply."""
        self.show_message(response_headline(task), response_body(task))

    # -- inspection helpers (tests) ----------------------------------------

    @property
    def headline_text(self) -> str:
        return self.headline_label.text()

    @property
    def body_text(self) -> str:
        return self.body_edit.toPlainText()
