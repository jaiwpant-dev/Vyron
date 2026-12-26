"""Dedicated pages (Alpha 0.15): Welcome, Tasks, History.

Per the VYRON UI specification each capability has its own
destination: the chat welcome state, a Tasks workspace fed by real
task history, and a History workspace for conversations. Nothing
here invents data; empty states say so plainly.
"""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from vyron.app.orb import OrbWidget

QUICK_ACTIONS = (
    ("✎  Write Code", "Write code for: "),
    ("☰  Plan a Task", "Plan this task step by step: "),
    ("▦  Analyze Data", "Analyze this data: "),
    ("⌕  Search Web", "Search the web for: "),
)


def greeting_for_hour(hour: int) -> str:
    if hour < 12:
        return "Good morning"
    if hour < 17:
        return "Good afternoon"
    return "Good evening"


class WelcomeView(QWidget):
    """Glass orb, greeting, and four functional quick actions."""

    quick_action = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.orb = OrbWidget()
        self.orb.setFixedSize(210, 210)
        self.greeting_label = QLabel(
            greeting_for_hour(datetime.now().hour)
        )
        self.greeting_label.setObjectName("greetingLabel")
        self.greeting_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        prompt = QLabel("What can I help you with?")
        prompt.setObjectName("welcomePrompt")
        prompt.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.quick_buttons: list[QPushButton] = []
        actions = QGridLayout()
        actions.setSpacing(12)
        for index, (label, prefill) in enumerate(QUICK_ACTIONS):
            button = QPushButton(label)
            button.setObjectName("quickAction")
            button.setToolTip(
                "Starts the message below; edit it, then send."
            )
            button.clicked.connect(
                lambda _checked=False, text=prefill:
                self.quick_action.emit(text)
            )
            button.setMinimumWidth(150)
            self.quick_buttons.append(button)
            actions.addWidget(button, index // 2, index % 2)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 12)
        layout.setSpacing(14)
        layout.addStretch(1)
        layout.addWidget(
            self.orb, alignment=Qt.AlignmentFlag.AlignHCenter
        )
        layout.addWidget(self.greeting_label)
        layout.addWidget(prompt)
        layout.addSpacing(10)
        actions_row = QHBoxLayout()
        actions_row.addStretch(1)
        actions_row.addLayout(actions)
        actions_row.addStretch(1)
        layout.addLayout(actions_row)
        layout.addStretch(2)


def _card(title: str, meta: str, badge: str, object_prefix: str):
    frame = QFrame()
    frame.setObjectName(f"{object_prefix}Card")
    title_label = QLabel(title)
    title_label.setObjectName(f"{object_prefix}Title")
    title_label.setWordWrap(True)
    meta_label = QLabel(meta)
    meta_label.setObjectName(f"{object_prefix}Meta")
    meta_label.setWordWrap(True)
    badge_label = QLabel(badge)
    badge_label.setObjectName("statusBadge")
    top = QHBoxLayout()
    top.setContentsMargins(0, 0, 0, 0)
    top.addWidget(title_label, stretch=1)
    top.addWidget(badge_label, alignment=Qt.AlignmentFlag.AlignTop)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 12, 16, 12)
    layout.setSpacing(4)
    layout.addLayout(top)
    layout.addWidget(meta_label)
    return frame


def _scroll_list(object_name: str) -> QListWidget:
    widget = QListWidget()
    widget.setObjectName(object_name)
    widget.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
    widget.setSpacing(8)
    return widget


class TasksPage(QWidget):
    """Real task history with status filters and search."""

    task_opened = Signal(str)
    FILTERS = ("All", "Active", "Pending", "Completed", "Failed")
    _GROUPS = {
        "Active": {"running", "planning", "waiting_confirmation"},
        "Pending": {"queued"},
        "Completed": {"completed"},
        "Failed": {"failed", "stopped", "aborted"},
    }

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tasks: list[dict] = []
        self._filter = "All"

        title = QLabel("Tasks")
        title.setObjectName("pageTitle")
        subtitle = QLabel(
            "Every request VYRON has worked on. Open one to see its "
            "execution timeline and verification."
        )
        subtitle.setObjectName("pageSubtitle")
        subtitle.setWordWrap(True)
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search tasks...")
        self.search_input.textChanged.connect(self._render)
        self.filter_buttons: dict[str, QPushButton] = {}
        filters = QHBoxLayout()
        filters.setSpacing(8)
        for name in self.FILTERS:
            button = QPushButton(name)
            button.clicked.connect(
                lambda _checked=False, n=name: self.set_filter(n)
            )
            self.filter_buttons[name] = button
            filters.addWidget(button)
        filters.addStretch(1)
        self.task_list = _scroll_list("taskList")
        self.task_list.itemClicked.connect(self._on_clicked)
        self.task_list.itemDoubleClicked.connect(self._on_clicked)
        self.empty_label = QLabel(
            "No tasks yet. Ask VYRON to do something in Chat and it "
            "will appear here."
        )
        self.empty_label.setObjectName("emptyLabel")
        self.empty_label.setWordWrap(True)
        self.open_button = QPushButton("Open in Execution Monitor")
        self.open_button.setObjectName("sendButton")
        self.open_button.clicked.connect(self._open_selected)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 28, 32, 24)
        layout.setSpacing(12)
        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addWidget(self.search_input)
        layout.addLayout(filters)
        layout.addWidget(self.empty_label)
        layout.addWidget(self.task_list, stretch=1)
        layout.addWidget(self.open_button)
        self.set_filter("All")

    def set_tasks(self, tasks: list[dict]) -> None:
        self._tasks = list(tasks)
        self._render()

    def set_filter(self, name: str) -> None:
        self._filter = name
        for key, button in self.filter_buttons.items():
            button.setObjectName(
                "filterButtonActive" if key == name else "filterButton"
            )
            button.style().unpolish(button)
            button.style().polish(button)
        self._render()

    @property
    def current_filter(self) -> str:
        return self._filter

    def visible_tasks(self) -> list[dict]:
        query = self.search_input.text().strip().lower()
        group = self._GROUPS.get(self._filter)
        result = []
        for task in self._tasks:
            if group is not None and task.get("status") not in group:
                continue
            haystack = (
                f"{task.get('original_request', '')} "
                f"{task.get('interpreted_intent', '')} "
                f"{task.get('status', '')}"
            ).lower()
            if query and query not in haystack:
                continue
            result.append(task)
        return result

    def _render(self) -> None:
        self.task_list.clear()
        tasks = self.visible_tasks()
        self.empty_label.setVisible(not tasks)
        self.open_button.setEnabled(bool(tasks))
        for task in tasks:
            status = str(task.get("status", "")).replace("_", " ")
            created = str(task.get("created_at", ""))[:19].replace(
                "T", " "
            )
            updated = str(task.get("updated_at", ""))[:19].replace(
                "T", " "
            )
            meta = f"Created {created}  •  Updated {updated}"
            if task.get("result_summary"):
                meta += f"\n{task['result_summary'][:160]}"
            item = QListWidgetItem(
                str(task.get("original_request", "Task")),
                self.task_list,
            )
            item.setData(Qt.ItemDataRole.UserRole, task.get("id"))
            card = _card(
                str(task.get("original_request", "Task")),
                meta, status.title(), "task",
            )
            from PySide6.QtCore import QSize
            item.setSizeHint(QSize(0, 98))
            self.task_list.addItem(item)
            self.task_list.setItemWidget(item, card)
        if tasks:
            self.task_list.setCurrentRow(0)

    def _selected_id(self) -> str | None:
        item = self.task_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _on_clicked(self, item) -> None:
        task_id = item.data(Qt.ItemDataRole.UserRole)
        if task_id:
            self.task_opened.emit(task_id)

    def _open_selected(self) -> None:
        task_id = self._selected_id()
        if task_id:
            self.task_opened.emit(task_id)


class HistoryPage(QWidget):
    """Conversation history: search, open, rename, archive, delete."""

    conversation_opened = Signal(str)
    rename_requested = Signal(str)
    archive_requested = Signal(str, bool)
    delete_requested = Signal(str)
    new_chat_requested = Signal()
    clear_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._conversations: list[dict] = []

        title = QLabel("History")
        title.setObjectName("pageTitle")
        subtitle = QLabel(
            "Past conversations stored on this device only."
        )
        subtitle.setObjectName("pageSubtitle")
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search conversations...")
        self.search_input.textChanged.connect(self._render)
        self.show_archived = QCheckBox("Show archived")
        self.show_archived.toggled.connect(self._render)
        self.history_list = _scroll_list("historyList")
        self.history_list.itemDoubleClicked.connect(
            lambda item: self.conversation_opened.emit(
                item.data(Qt.ItemDataRole.UserRole)
            )
        )
        self.empty_label = QLabel(
            "No conversations yet. New chats will appear here."
        )
        self.empty_label.setObjectName("emptyLabel")
        self.empty_label.setWordWrap(True)

        self.open_button = QPushButton("Open")
        self.open_button.setObjectName("sendButton")
        self.open_button.clicked.connect(
            lambda: self._emit(self.conversation_opened)
        )
        self.rename_button = QPushButton("Rename")
        self.rename_button.clicked.connect(
            lambda: self._emit(self.rename_requested)
        )
        self.archive_button = QPushButton("Archive")
        self.archive_button.clicked.connect(self._toggle_archive)
        self.delete_button = QPushButton("Delete")
        self.delete_button.setObjectName("abortButton")
        self.delete_button.clicked.connect(
            lambda: self._emit(self.delete_requested)
        )
        self.new_button = QPushButton("New chat")
        self.new_button.clicked.connect(self.new_chat_requested.emit)
        self.clear_button = QPushButton("Clear history")
        self.clear_button.clicked.connect(self.clear_requested.emit)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        for button in (
            self.open_button, self.rename_button, self.archive_button,
            self.delete_button,
        ):
            actions.addWidget(button)
        actions.addStretch(1)
        second = QHBoxLayout()
        second.setSpacing(8)
        second.addWidget(self.new_button)
        second.addWidget(self.clear_button)
        second.addStretch(1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 28, 32, 24)
        layout.setSpacing(12)
        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addWidget(self.search_input)
        layout.addWidget(self.show_archived)
        layout.addWidget(self.empty_label)
        layout.addWidget(self.history_list, stretch=1)
        layout.addLayout(actions)
        layout.addLayout(second)

    def set_conversations(self, conversations: list[dict]) -> None:
        self._conversations = list(conversations)
        self._render()

    def visible_conversations(self) -> list[dict]:
        query = self.search_input.text().strip().lower()
        result = []
        for conversation in self._conversations:
            if conversation.get("archived") and not (
                self.show_archived.isChecked()
            ):
                continue
            haystack = (
                f"{conversation.get('title', '')} "
                f"{conversation.get('preview') or ''}"
            ).lower()
            if query and query not in haystack:
                continue
            result.append(conversation)
        return result

    def _render(self) -> None:
        self.history_list.clear()
        conversations = self.visible_conversations()
        self.empty_label.setVisible(not conversations)
        for button in (
            self.open_button, self.rename_button,
            self.archive_button, self.delete_button,
        ):
            button.setEnabled(bool(conversations))
        for conversation in conversations:
            updated = str(
                conversation.get("updated_at", "")
            )[:19].replace("T", " ")
            preview = (conversation.get("preview") or "")[:140]
            meta = f"Last activity {updated}"
            if preview:
                meta += f"\n{preview}"
            badge = (
                "Archived" if conversation.get("archived") else "Chat"
            )
            item = QListWidgetItem(
                str(conversation.get("title", "New chat")),
                self.history_list,
            )
            item.setData(Qt.ItemDataRole.UserRole, conversation.get("id"))
            item.setData(
                Qt.ItemDataRole.UserRole + 1,
                bool(conversation.get("archived")),
            )
            card = _card(
                str(conversation.get("title", "New chat")),
                meta, badge, "history",
            )
            from PySide6.QtCore import QSize
            item.setSizeHint(QSize(0, 98))
            self.history_list.addItem(item)
            self.history_list.setItemWidget(item, card)
        if conversations:
            self.history_list.setCurrentRow(0)

    def _selected(self):
        return self.history_list.currentItem()

    def _emit(self, signal) -> None:
        item = self._selected()
        if item is not None:
            signal.emit(item.data(Qt.ItemDataRole.UserRole))

    def _toggle_archive(self) -> None:
        item = self._selected()
        if item is not None:
            self.archive_requested.emit(
                item.data(Qt.ItemDataRole.UserRole),
                not bool(item.data(Qt.ItemDataRole.UserRole + 1)),
            )
