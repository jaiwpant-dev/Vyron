"""Chat section (Alpha 0.15): message bubbles + composer.

The conversation gets its own surface, separate from the Process
(Execution Monitor) panel: user and VYRON messages appear as bubbles
in a scrolling history, and the composer at the bottom carries the
attach (+) button, the text field, the Speak (microphone) button,
and Send - the layout people expect from a modern assistant.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from vyron.app.theme import THEME

WELCOME_MESSAGE = "Hello, I am VYRON."


class _Bubble(QFrame):
    speak_requested = Signal(str)

    def __init__(self, role: str, text: str, parent=None) -> None:
        super().__init__(parent)
        self.role = role
        self.text = text
        self.setObjectName(
            "userBubble" if role == "user" else "vyronBubble"
        )
        self.setMaximumWidth(560)
        self.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
        )
        sender = QLabel("You" if role == "user" else "VYRON")
        sender.setObjectName("bubbleSender")
        body = QLabel(text)
        body.setObjectName("bubbleText")
        body.setWordWrap(True)
        body.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 9, 14, 8)
        layout.setSpacing(2)
        layout.addWidget(sender)
        layout.addWidget(body)
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(2)
        copy_button = QPushButton("Copy")
        copy_button.setObjectName("bubbleAction")
        copy_button.setToolTip("Copy this message")
        copy_button.clicked.connect(
            lambda: QGuiApplication.clipboard().setText(text)
        )
        actions.addWidget(copy_button)
        if role != "user":
            speak_button = QPushButton("Speak")
            speak_button.setObjectName("bubbleAction")
            speak_button.setToolTip("Read this reply aloud")
            speak_button.clicked.connect(
                lambda: self.speak_requested.emit(text)
            )
            actions.addWidget(speak_button)
        actions.addStretch(1)
        layout.addLayout(actions)


class ChatPanel(QFrame):
    """Scrolling conversation history with message bubbles."""

    speak_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("chatPanel")
        self._messages: list[tuple[str, str]] = []

        self._history_widget = QWidget()
        self._history_widget.setObjectName("chatHistory")
        self._history = QVBoxLayout(self._history_widget)
        self._history.setContentsMargins(6, 6, 6, 6)
        self._history.setSpacing(10)
        self._history.addStretch(1)

        self._scroll = QScrollArea()
        self._scroll.setObjectName("chatScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._scroll.setWidget(self._history_widget)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(
            THEME.spacing_lg, THEME.spacing_md,
            THEME.spacing_lg, THEME.spacing_md,
        )
        layout.setSpacing(THEME.spacing_sm)
        layout.addWidget(self._scroll, stretch=1)

    # -- messages ------------------------------------------------------

    def add_message(self, role: str, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        role = "user" if role == "user" else "vyron"
        self._messages.append((role, text))
        bubble = _Bubble(role, text)
        bubble.speak_requested.connect(self.speak_requested.emit)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        if role == "user":
            row.addStretch(1)
            row.addWidget(bubble)
        else:
            avatar = QLabel("◉")
            avatar.setObjectName("bubbleSender")
            avatar.setToolTip("VYRON")
            row.addWidget(avatar, alignment=Qt.AlignmentFlag.AlignTop)
            row.addWidget(bubble)
            row.addStretch(1)
        # Insert before the trailing stretch.
        self._history.insertLayout(self._history.count() - 1, row)
        QTimer.singleShot(30, self._scroll_to_bottom)

    def _scroll_to_bottom(self) -> None:
        bar = self._scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    @property
    def messages(self) -> list[tuple[str, str]]:
        return list(self._messages)

    def load_messages(self, messages) -> None:
        """Replace the visible history (switching conversations)."""
        self.clear()
        for role, text in messages:
            self.add_message(role, text)

    def clear(self) -> None:
        self._messages.clear()
        while self._history.count() > 1:
            item = self._history.takeAt(0)
            layout = item.layout()
            if layout is not None:
                while layout.count():
                    child = layout.takeAt(0)
                    widget = child.widget()
                    if widget is not None:
                        # Detach immediately: deleteLater alone
                        # leaves stale bubbles painted on resize.
                        widget.setParent(None)
                        widget.deleteLater()
                layout.deleteLater()
        # Empty state: a clean window, no instructional clutter.


class Composer(QFrame):
    """Attach + text field + Speak + Send, with an attachment chip."""

    submit_requested = Signal()
    attach_requested = Signal()
    mic_requested = Signal()
    attachment_cleared = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("composer")

        self.attachment_chip = QFrame()
        self.attachment_chip.setObjectName("attachmentChip")
        self.attachment_label = QLabel("")
        self.attachment_label.setObjectName("attachmentLabel")
        self.attachment_remove = QPushButton("✕")
        self.attachment_remove.setObjectName("attachmentRemove")
        self.attachment_remove.setFixedSize(24, 24)
        self.attachment_remove.setToolTip("Remove attachment")
        self.attachment_remove.clicked.connect(self._clear_attachment)
        chip_layout = QHBoxLayout(self.attachment_chip)
        chip_layout.setContentsMargins(12, 4, 6, 4)
        chip_layout.setSpacing(6)
        chip_layout.addWidget(QLabel("📎"))
        chip_layout.addWidget(self.attachment_label)
        chip_layout.addWidget(self.attachment_remove)
        self.attachment_chip.setVisible(False)

        self.attach_button = QPushButton("+")
        self.attach_button.setObjectName("attachButton")
        self.attach_button.setFixedSize(48, 48)
        self.attach_button.setToolTip(
            "Attach a file. Text files are read on this laptop and "
            "included only in the message you send; images and "
            "documents are attached by name only for now."
        )
        self.attach_button.clicked.connect(self.attach_requested.emit)

        self.input = QLineEdit()
        self.input.setObjectName("commandInput")
        self.input.setPlaceholderText(
            "Type your message..."
        )
        self.input.setFixedHeight(48)
        self.input.returnPressed.connect(self.submit_requested.emit)

        self.mic_button = QPushButton("🎙  Speak (F9)")
        self.mic_button.setObjectName("micButton")
        self.mic_button.setFixedHeight(48)
        self.mic_button.setMinimumWidth(118)
        self.mic_button.clicked.connect(self.mic_requested.emit)

        self.send_button = QPushButton("Send")
        self.send_button.setObjectName("sendButton")
        self.send_button.setFixedHeight(48)
        self.send_button.setMinimumWidth(72)
        self.send_button.clicked.connect(self.submit_requested.emit)

        chip_row = QHBoxLayout()
        chip_row.setContentsMargins(0, 0, 0, 0)
        chip_row.addWidget(self.attachment_chip)
        chip_row.addStretch(1)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(THEME.spacing_sm)
        row.addWidget(self.attach_button)
        row.addWidget(self.input, stretch=1)
        row.addWidget(self.mic_button)
        row.addWidget(self.send_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)
        layout.addLayout(chip_row)
        layout.addLayout(row)

    # -- attachment chip -------------------------------------------------

    def show_attachment(self, label: str, note: str = "") -> None:
        self.attachment_label.setText(
            label + (f" — {note}" if note else "")
        )
        self.attachment_chip.setVisible(True)

    def hide_attachment(self) -> None:
        self.attachment_chip.setVisible(False)
        self.attachment_label.setText("")

    def _clear_attachment(self) -> None:
        self.hide_attachment()
        self.attachment_cleared.emit()
