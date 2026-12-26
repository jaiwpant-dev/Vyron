"""Main dashboard window.

Alpha 0.4 layout: the Response panel (VYRON's latest reply in plain
language) is the primary surface, the Execution Monitor below it shows
live plan progress with Stop/Abort, and the Activity log is secondary
and collapsed by default. Alpha 0.7 adds a confirmation panel with
Confirm/Cancel for consequential actions. Alpha 0.8 adds push-to-talk
voice: a Speak button (shortcut F9, chosen because Ctrl+Space clashes
with input-method and editor shortcuts) toggles recording, the orb and
state label show Listening/Transcribing, the transcript is submitted
through the same engine path as typed text, and a short reply summary
is spoken with the built-in Windows voices unless muted. Everything
renders from the core event stream; the UI never blocks on tool
execution or voice work.

Alpha 0.11 adds the local wake word: a Wake word On/Off toggle
(off by default) with a visible listening indicator and a
"Waiting for wake word" orb state, silence auto-stop, and
watchdog recovery so voice can never appear stuck.

Alpha 0.11.1 voice deep-fix: a live microphone level bar (so a
dead or muted microphone is visible immediately, not a spinning
orb), a distinct Transcribing orb state with elapsed seconds,
wake-word download progress in the panel, and honest stage
messages for every voice failure.

Alpha 0.14 is the UI overhaul: a left navigation rail, the animated
orb column, a separate Chat section (message bubbles, scrolling
history, composer with file attach, Speak and Send), and a separate
Process panel (Execution Monitor, latest reply, activity log) on the
right, plus a Settings dialog. All voice, confirmation and engine
behaviour is unchanged; only the surfaces moved.

Alpha 0.15 implements the VYRON UI design specification: light
theme, fixed left sidebar (orb/logo, Chat/Tasks/History/Settings,
Ready-to-assist status, labelled VYRON-1.0 model placeholder,
profile), chat welcome with prominent glass orb and quick actions,
truthful Think/Plan/Execute top bar, dedicated Tasks and History
pages, Execution Monitor as its own view opened explicitly, and a
Settings page whose choices persist. The window still fits the
available screen area so the taskbar never covers the composer.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QInputDialog,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from vyron import __version__
from vyron.app.attachments import Attachment, load_attachment
from vyron.app.chat_panel import ChatPanel, Composer
from vyron.app.confirmation_panel import ConfirmationPanel
from vyron.app.execution_monitor import ExecutionMonitor
from vyron.app.floating_widget import FloatingWidget
from vyron.app.orb import OrbWidget
from vyron.app.qt_adapter import QtEventAdapter
from vyron.app.response_panel import ResponsePanel
from vyron.app.pages import HistoryPage, TasksPage, WelcomeView
from vyron.app.settings_panel import SettingsPage
from vyron.app.theme import THEME, THEMES
from vyron.app.view_models import (
    outcome_kind,
    outcome_label,
    response_body,
    response_headline,
    session_state_label,
)
from vyron.core.engine import VyronEngine
from vyron.core.events import Event, EventType
from vyron.core.models import SessionState, Task
from vyron.voice.controller import (
    VoiceController,
    VoiceState,
    build_default_voice_controller,
)
from vyron.voice.tts import completion_ack, spoken_chat_reply, spoken_summary

_TERMINAL_EVENTS = {
    EventType.TASK_COMPLETED,
    EventType.TASK_FAILED,
    EventType.TASK_STOPPED,
    EventType.TASK_ABORTED,
}

MIC_SHORTCUT = "F9"


class MainWindow(QMainWindow):
    # Voice callbacks arrive on worker threads; these signals marshal
    # them onto the UI thread.
    _voice_state_changed = Signal(str)
    _voice_transcript = Signal(str)
    _voice_error = Signal(str)
    _voice_notice = Signal(str)
    _wake_changed = Signal(bool, str)

    def __init__(
        self,
        engine: VyronEngine,
        voice_controller: VoiceController | None = None,
        chat_repository=None,
    ) -> None:
        super().__init__()
        self._engine = engine
        self._voice = voice_controller or build_default_voice_controller()
        self._current_task_id: str | None = None
        self._last_command_was_voice = False
        self._attachment: Attachment | None = None
        self._chat_replied: set[str] = set()
        self._settings_dialog: SettingsPage | None = None
        self.theme_name = "light"
        self._current_page = "chat"
        # Chat history: persistent repository from the engine when
        # available, otherwise session-only in-memory history.
        self._chat_repo = chat_repository or getattr(
            engine, "chat_repository", None
        )
        self._task_repo = getattr(engine, "task_repository", None)
        self._pref_repo = getattr(
            engine, "preference_repository", None
        )
        if self._chat_repo is None:
            from vyron.storage.db import Database
            from vyron.storage.repositories import (
                ChatRepository,
                PreferenceRepository,
                TaskRepository,
            )

            _db = Database(":memory:")
            self._chat_repo = ChatRepository(_db)
            if self._task_repo is None:
                self._task_repo = TaskRepository(_db)
            if self._pref_repo is None:
                self._pref_repo = PreferenceRepository(_db)
        self._conversation_id: str | None = None
        self._task_conversations: dict[str, str] = {}
        self._sidebar_open = True
        self._sidebar_animation: QPropertyAnimation | None = None
        self.setWindowTitle(f"VYRON {__version__}")
        # Responsive minimum: usable on small laptop screens, and
        # the default size is fitted to the available work area
        # (taskbar excluded) in _fit_to_available_screen().
        self.setMinimumSize(760, 520)
        self.resize(1280, 820)
        self._fit_to_available_screen()

        self.orb = OrbWidget()
        # Compact header orb: present and animated, not dominating.
        self.orb.setFixedSize(52, 52)
        self._state_label = QLabel("Standby")
        self._state_label.setObjectName("stateLabel")
        self._state_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hero_state = self._state_label
        title_label = QLabel("VYRON")
        title_label.setObjectName("appTitle")
        version_label = QLabel(f"Version {__version__}")
        version_label.setObjectName("versionLabel")
        self.voice_status_label = QLabel("")
        self.voice_status_label.setObjectName("voiceStatus")
        self.voice_status_label.setWordWrap(True)
        self.voice_status_label.setMinimumHeight(42)
        self.voice_status_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft
        )
        # Live microphone level (Alpha 0.11.1): the bar moves while
        # recording or wake-listening, so "VYRON hears nothing" is
        # visible at a glance instead of looking like a stuck orb.
        self.mic_level_bar = QProgressBar()
        self.mic_level_bar.setObjectName("micLevelBar")
        self.mic_level_bar.setRange(0, 100)
        self.mic_level_bar.setValue(0)
        self.mic_level_bar.setTextVisible(False)
        self.mic_level_bar.setFixedHeight(10)
        self.mic_level_label = QLabel("Microphone level: -")
        self.mic_level_label.setObjectName("micLevelLabel")
        self.mic_level_label.setAlignment(Qt.AlignmentFlag.AlignLeft)
        # Composer (Alpha 0.14): attach + message field + Speak + Send.
        self.composer = Composer()
        self.input = self.composer.input
        self.input.returnPressed.connect(self._submit)
        self.composer.submit_requested.connect(self._submit)
        self.composer.attach_requested.connect(self._pick_attachment)
        self.composer.mic_requested.connect(self._toggle_voice)
        self.composer.attachment_cleared.connect(
            self._clear_attachment
        )
        self.attach_button = self.composer.attach_button
        self.send_button = self.composer.send_button
        self.mic_button = self.composer.mic_button
        self.mic_button.setToolTip(
            "Push-to-talk: click (or press F9; on some laptops "
            "Fn+F9) and speak your command. Recording stops by "
            "itself when you finish speaking, or click again to "
            "stop now. Only the command recording is sent to Groq "
            "Whisper for transcription."
        )
        self._mic_shortcut = QShortcut(QKeySequence(MIC_SHORTCUT), self)
        self._mic_shortcut.activated.connect(self._toggle_voice)

        self.wake_button = QPushButton("Wake word: Off")
        self.wake_button.setObjectName("wakeButton")
        self.wake_button.setFixedHeight(36)
        self.wake_button.setToolTip(
            "Hands-free listening for 'hey VYRON'. Detection runs "
            "entirely on this laptop; standby audio never leaves "
            "the machine and is never recorded. Only the command "
            "you say after the wake word is sent to Groq Whisper, "
            "exactly like push-to-talk. Off by default."
        )
        self.wake_button.clicked.connect(self._toggle_wake)
        self.wake_status_label = QLabel("")
        self.wake_status_label.setObjectName("voiceStatus")
        self.wake_status_label.setWordWrap(True)
        self.wake_status_label.setMinimumHeight(54)
        self.wake_status_label.setAlignment(Qt.AlignmentFlag.AlignLeft)

        self.chip_buttons = []

        floating_button = QPushButton("Floating")
        floating_button.setFixedHeight(THEME.button_height_small)
        floating_button.clicked.connect(self._toggle_floating)
        self.mute_button = QPushButton()
        self.mute_button.setObjectName("muteButton")
        self.mute_button.setToolTip(
            "Turn spoken replies on or off. The full reply always "
            "appears in the Response panel."
        )
        self.mute_button.setFixedHeight(THEME.button_height_small)
        self.mute_button.clicked.connect(self._toggle_mute)
        self._refresh_mute_button()
        stop_speaking_button = QPushButton("Stop speaking")
        stop_speaking_button.setObjectName("stopSpeakingButton")
        stop_speaking_button.setFixedHeight(THEME.button_height_small)
        stop_speaking_button.clicked.connect(self._voice.stop_speaking)

        self.response = ResponsePanel()
        self.confirmation = ConfirmationPanel(engine.confirmation_broker)
        self.monitor = ExecutionMonitor(engine)
        # The existing Stop/Abort controls also interrupt speech.
        self.monitor.stop_button.clicked.connect(self._voice.stop_speaking)
        self.monitor.abort_button.clicked.connect(self._voice.stop_speaking)

        # Activity log: secondary detail, collapsed by default.
        self._log = QListWidget()
        self._log.setObjectName("activityLog")
        self._log.setMaximumHeight(120)
        self._log.setVisible(False)
        self._log_toggle = QPushButton("Activity log  ▸")
        self._log_toggle.setFixedHeight(THEME.button_height_small)
        self._log_toggle.setObjectName("collapseToggle")
        self._log_toggle.clicked.connect(self._toggle_log)

        # ---- Alpha 0.15 shell --------------------------------------
        # Fixed left sidebar | page stack (Chat/Tasks/History/
        # Settings/Execution Monitor). Chat is the default page and
        # is never crowded with utility panels.
        self.chat = ChatPanel()
        self.chat.speak_requested.connect(
            lambda text: self._voice.announce(text)
        )
        self.welcome = WelcomeView()
        self.welcome.quick_action.connect(self._quick_action)
        self._chat_stack = QStackedWidget()
        self._chat_stack.addWidget(self.welcome)
        self._chat_stack.addWidget(self.chat)

        # Top bar: waveform/state, Think/Plan/Execute, model, theme.
        self.mode_labels: dict[str, QLabel] = {}
        mode_row = QHBoxLayout()
        mode_row.setSpacing(6)
        mode_row.setSizeConstraint(QHBoxLayout.SizeConstraint.SetFixedSize)
        for mode in ("Think", "Plan", "Execute"):
            label = QLabel(mode)
            label.setObjectName("modePill")
            label.setFixedWidth(70)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setToolTip(
                f"{mode} lights up only while VYRON is actually "
                f"{mode.lower()}ing."
            )
            self.mode_labels[mode] = label
            mode_row.addWidget(label)
        self.model_combo = QComboBox()
        self.model_combo.addItem("VYRON-1.0 (placeholder)")
        self.model_combo.setEnabled(False)
        self.model_combo.setMaximumWidth(112)
        self.model_combo.setToolTip(
            "Placeholder model name. The actual brain provider is "
            "shown in Settings."
        )
        self.theme_button = QPushButton("☾")
        self.theme_button.setObjectName("headerButton")
        self.theme_button.setToolTip("Switch light / dark theme")
        self.theme_button.clicked.connect(self._toggle_theme)
        self.nav_process_button = QPushButton("Monitor")
        self.nav_process_button.setObjectName("headerButton")
        self.nav_process_button.setToolTip(
            "Open the Execution Monitor for the current task"
        )
        self.nav_process_button.clicked.connect(
            lambda: self.show_page("monitor")
        )
        top_bar = QHBoxLayout()
        top_bar.setSpacing(THEME.spacing_sm)
        mode_widget = QWidget()
        mode_widget.setLayout(mode_row)
        top_bar.addWidget(mode_widget)
        top_bar.addStretch(1)
        top_bar.addWidget(self.nav_process_button)
        top_bar.addWidget(self.model_combo)
        top_bar.addWidget(self.theme_button)

        chat_page = QWidget()
        chat_layout = QVBoxLayout(chat_page)
        chat_layout.setContentsMargins(16, 14, 16, 16)
        chat_layout.setSpacing(THEME.spacing_md)
        chat_layout.addLayout(top_bar)
        chat_layout.addWidget(self._chat_stack, stretch=1)
        chat_layout.addWidget(self.confirmation)
        chat_layout.addWidget(self.composer)

        self.tasks_page = TasksPage()
        self.tasks_page.task_opened.connect(self.open_task_detail)
        self.history_page = HistoryPage()
        self.history_page.conversation_opened.connect(
            self._history_open
        )
        self.history_page.rename_requested.connect(
            self._history_rename
        )
        self.history_page.archive_requested.connect(
            self._history_archive
        )
        self.history_page.delete_requested.connect(
            self._history_delete
        )
        self.history_page.new_chat_requested.connect(
            lambda: (self.new_chat(), self.show_page("chat"))
        )
        self.history_page.clear_requested.connect(
            lambda: self.clear_chat_history(confirm=True)
        )
        # Compatibility aliases for the conversation list.
        self.conversation_list = self.history_page.history_list
        self.new_chat_button = self.history_page.new_button
        self.delete_chat_button = self.history_page.delete_button
        self.clear_history_button = self.history_page.clear_button

        self.settings_page = SettingsPage(self)
        self._settings_dialog = self.settings_page

        # Execution Monitor: dedicated view, explicit access only.
        self.process_panel = QWidget()
        monitor_layout = QVBoxLayout(self.process_panel)
        monitor_layout.setContentsMargins(32, 24, 32, 24)
        monitor_layout.setSpacing(THEME.spacing_md)
        monitor_title = QLabel("Execution Monitor")
        monitor_title.setObjectName("pageTitle")
        monitor_subtitle = QLabel(
            "Real execution stages for the selected task. "
            "Verification is reported separately from execution."
        )
        monitor_subtitle.setObjectName("pageSubtitle")
        monitor_subtitle.setWordWrap(True)
        back_button = QPushButton("← Back to Tasks")
        back_button.setObjectName("headerButton")
        back_button.clicked.connect(lambda: self.show_page("tasks"))
        title_row = QHBoxLayout()
        title_row.addWidget(monitor_title)
        title_row.addStretch(1)
        title_row.addWidget(back_button)
        log_row = QHBoxLayout()
        log_row.setContentsMargins(0, 0, 0, 0)
        log_row.addWidget(self._log_toggle)
        log_row.addStretch(1)
        monitor_layout.addLayout(title_row)
        monitor_layout.addWidget(monitor_subtitle)
        monitor_layout.addWidget(self.monitor, stretch=1)
        monitor_layout.addWidget(self.response)
        monitor_layout.addLayout(log_row)
        monitor_layout.addWidget(self._log)

        self.pages = QStackedWidget()
        self._page_index = {}
        for name, page in (
            ("chat", chat_page),
            ("tasks", self.tasks_page),
            ("history", self.history_page),
            ("settings", self.settings_page),
            ("monitor", self.process_panel),
        ):
            self._page_index[name] = self.pages.addWidget(page)

        # Fixed left sidebar.
        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(232)
        sidebar_layout = QVBoxLayout(self.sidebar)
        sidebar_layout.setContentsMargins(16, 18, 16, 16)
        sidebar_layout.setSpacing(THEME.spacing_sm)
        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        brand_row.addWidget(self.orb)
        brand_text = QVBoxLayout()
        brand_text.setSpacing(0)
        brand_text.addWidget(title_label)
        subtitle_label = QLabel("Your AI Agent")
        subtitle_label.setObjectName("appSubtitle")
        brand_text.addWidget(subtitle_label)
        brand_row.addLayout(brand_text)
        brand_row.addStretch(1)
        sidebar_layout.addLayout(brand_row)
        sidebar_layout.addSpacing(14)
        self.nav_buttons: dict[str, QPushButton] = {}
        for name, label in (
            ("chat", "💬   Chat"),
            ("tasks", "✓   Tasks"),
            ("history", "◷   History"),
            ("settings", "⚙   Settings"),
        ):
            button = QPushButton(label)
            button.setObjectName("navButton")
            button.setFixedHeight(44)
            button.clicked.connect(
                lambda _checked=False, n=name: self.show_page(n)
            )
            self.nav_buttons[name] = button
            sidebar_layout.addWidget(button)
        self.nav_chat_button = self.nav_buttons["chat"]
        self.nav_tasks_button = self.nav_buttons["tasks"]
        self.nav_history_button = self.nav_buttons["history"]
        self.nav_settings_button = self.nav_buttons["settings"]
        self.sidebar_toggle_button = self.nav_chat_button
        sidebar_layout.addStretch(1)
        sidebar_layout.addWidget(self.mic_level_bar)
        sidebar_layout.addWidget(self.mic_level_label)
        sidebar_layout.addWidget(self.voice_status_label)
        sidebar_layout.addWidget(self.wake_status_label)
        self.ready_label = QLabel("●  Ready to assist")
        self.ready_label.setObjectName("readyLabel")
        sidebar_layout.addWidget(self.wake_button)
        sidebar_layout.addWidget(self.ready_label)
        model_label = QLabel("Model: VYRON-1.0 (placeholder)")
        model_label.setObjectName("modelPlaceholder")
        sidebar_layout.addWidget(model_label)
        self.profile_button = QPushButton("👤   Profile")
        self.profile_button.setObjectName("profileButton")
        self.profile_button.setToolTip(
            "Profile and preferences live in Settings"
        )
        self.profile_button.clicked.connect(
            lambda: self.show_page("settings")
        )
        sidebar_layout.addWidget(self.profile_button)
        sidebar_layout.addWidget(self.mute_button)
        sidebar_layout.addWidget(stop_speaking_button)
        self.nav_floating_button = floating_button
        sidebar_layout.addWidget(self.nav_floating_button)
        sidebar_layout.addWidget(version_label)

        main_row = QHBoxLayout()
        main_row.setContentsMargins(12, 12, 12, 12)
        main_row.setSpacing(THEME.spacing_md)
        main_row.addWidget(self.sidebar)
        main_row.addWidget(self.pages, stretch=1)
        container = QWidget()
        container.setLayout(main_row)
        self.setCentralWidget(container)
        self.show_page("chat")
        self._load_initial_conversation()

        self._floating = FloatingWidget(engine)
        self._floating.stop_button.clicked.connect(self._voice.stop_speaking)
        self._adapter = QtEventAdapter(engine, self)
        self._adapter.event_received.connect(self._on_event)

        self._voice.on_state_change = (
            lambda state: self._voice_state_changed.emit(state.value)
        )
        self._voice.on_transcript = self._voice_transcript.emit
        self._voice.on_error = self._voice_error.emit
        self._voice.on_notice = self._voice_notice.emit
        self._voice.on_wake_change = (
            lambda enabled, message: self._wake_changed.emit(
                enabled, message
            )
        )
        self._voice_state_changed.connect(self._on_voice_state)
        self._voice_transcript.connect(self._on_transcript)
        self._voice_error.connect(self._on_voice_error)
        self._voice_notice.connect(self._on_voice_notice)
        self._wake_changed.connect(self._on_wake_changed)
        self._refresh_voice_status()
        self._refresh_wake_ui()
        # ~10 Hz meter / elapsed ticker for voice stages.
        self._voice_tick_timer = QTimer(self)
        self._voice_tick_timer.setInterval(100)
        self._voice_tick_timer.timeout.connect(self._voice_tick)
        self._voice_tick_timer.start()
        if self._voice.state is VoiceState.WAKE_LISTENING:
            self._on_voice_state(VoiceState.WAKE_LISTENING.value)
        self.input.setFocus()


    # -- window sizing (Alpha 0.14.1) ---------------------------------

    def _fit_to_available_screen(self) -> None:
        """Fit inside the available work area (taskbar excluded).

        The composer sits at the bottom of the window, so a window
        taller than the work area hides it behind the Windows
        taskbar. Size to at most the available geometry and centre
        within it.
        """
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        if available.width() <= 0 or available.height() <= 0:
            return
        width = min(1280, max(760, available.width() - 24))
        height = min(820, max(520, available.height() - 24))
        width = min(width, available.width())
        height = min(height, available.height())
        self.resize(width, height)
        x = available.x() + max(0, (available.width() - width) // 2)
        y = available.y() + max(0, (available.height() - height) // 2)
        self.move(x, y)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt naming
        super().showEvent(event)
        # Clamp once shown, in case the screen/taskbar changed
        # between construction and display.
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        if (
            self.width() > available.width()
            or self.height() > available.height()
            or not available.contains(self.frameGeometry())
        ):
            self._fit_to_available_screen()

    # -- navigation / pages (Alpha 0.15) -------------------------------

    @property
    def sidebar_open(self) -> bool:
        return self._sidebar_open

    @property
    def current_page(self) -> str:
        return self._current_page

    def set_sidebar_open(self, open_: bool, animate: bool = True) -> None:
        self._sidebar_open = open_
        self.sidebar.setVisible(open_)

    def _toggle_sidebar(self) -> None:
        self.set_sidebar_open(not self._sidebar_open)

    def show_page(self, name: str) -> None:
        if name not in self._page_index:
            return
        self._current_page = name
        self.pages.setCurrentIndex(self._page_index[name])
        for key, button in self.nav_buttons.items():
            button.setObjectName(
                "navButtonActive" if key == name else "navButton"
            )
            button.style().unpolish(button)
            button.style().polish(button)
        if name == "tasks":
            self.refresh_tasks()
        elif name == "history":
            self._refresh_conversation_list()
        elif name == "settings":
            self.settings_page.refresh()
        elif name == "chat":
            self.input.setFocus()

    def _quick_action(self, prefill: str) -> None:
        self.show_page("chat")
        self.input.setText(prefill)
        self.input.setFocus()
        self.input.setCursorPosition(len(prefill))

    # -- preferences / theme -------------------------------------------

    def save_preference(self, key: str, value: str) -> None:
        if self._pref_repo is not None:
            try:
                self._pref_repo.set(key, value)
            except Exception:
                pass

    def _preference(self, key: str, default: str = "") -> str:
        if self._pref_repo is None:
            return default
        try:
            return self._pref_repo.get(key, default) or default
        except Exception:
            return default

    def set_theme(self, name: str) -> None:
        if name not in THEMES:
            name = "light"
        self.theme_name = name
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(THEMES[name].stylesheet())
        self.theme_button.setText(
            "☀" if name == "dark" else "☾"
        )
        self.save_preference("theme", name)

    def _toggle_theme(self) -> None:
        self.set_theme(
            "dark" if self.theme_name == "light" else "light"
        )
        self.settings_page.refresh()

    def _apply_saved_preferences(self) -> None:
        theme = self._preference("theme", "light")
        if theme in THEMES and theme != "light":
            self.set_theme(theme)
        else:
            self.theme_name = "light"
            self.theme_button.setText("☾")
        language = self._preference("voice_language", "")
        if language in ("auto", "hi", "en"):
            setter = getattr(
                self._voice, "set_voice_language", None
            )
            if callable(setter):
                setter(language)
        engine = self._preference("tts_engine", "")
        if engine in ("edge", "sapi"):
            setter = getattr(self._voice, "set_tts_engine", None)
            if callable(setter):
                setter(engine)
        if self._preference("spoken_replies", "") == "0":
            self._voice.set_muted(True)
            self._refresh_mute_button()
        if self._preference("wake_enabled", "") == "1":
            self._voice.set_wake_enabled(True)
            self._refresh_wake_ui()
        self.settings_page.refresh()

    # -- tasks page / monitor detail -------------------------------------

    def refresh_tasks(self) -> None:
        records: dict[str, dict] = {}
        if self._task_repo is not None:
            try:
                for record in self._task_repo.list_tasks(limit=200):
                    records[record["id"]] = record
            except Exception:
                pass
        # Merge live in-memory tasks (newest truth).
        try:
            live = list(self._engine._tasks.values())
        except Exception:
            live = []
        for task in live:
            records[task.id] = {
                "id": task.id,
                "original_request": task.original_request,
                "interpreted_intent": task.interpreted_intent,
                "status": task.status.value,
                "created_at": task.created_at.isoformat(),
                "updated_at": task.updated_at.isoformat(),
                "result_summary": task.result_summary,
                "verification_result": task.verification_result.value,
            }
        ordered = sorted(
            records.values(),
            key=lambda r: r.get("created_at", ""),
            reverse=True,
        )
        self.tasks_page.set_tasks(ordered)

    def open_task_detail(self, task_id: str) -> None:
        live = self._engine.get_task(task_id)
        if live is not None:
            self._current_task_id = task_id
            self.monitor.show_task(live)
            self.response.show_task(live)
        elif self._task_repo is not None:
            record = self._task_repo.get_task(task_id)
            if record is not None:
                self.monitor.show_task_record(record)
                self.response.show_message(
                    "Task detail",
                    record.get("result_summary", "")
                    or "No result summary was recorded.",
                )
        self.show_page("monitor")

    # -- history page actions ---------------------------------------------

    def _history_open(self, conversation_id: str) -> None:
        self.open_conversation(conversation_id)
        self.show_page("chat")

    def _history_rename(self, conversation_id: str) -> None:
        current = ""
        for conversation in self._chat_repo.list_conversations():
            if conversation["id"] == conversation_id:
                current = conversation["title"]
                break
        title, ok = QInputDialog.getText(
            self, "Rename conversation", "Title:", text=current
        )
        if ok and title.strip():
            self._chat_repo.rename_conversation(
                conversation_id, title.strip()
            )
            self._refresh_conversation_list()

    def _history_archive(
        self, conversation_id: str, archived: bool
    ) -> None:
        self._chat_repo.set_archived(conversation_id, archived)
        self._refresh_conversation_list()

    def _history_delete(self, conversation_id: str) -> None:
        if QMessageBox.question(
            self, "Delete conversation",
            "Delete this conversation from history?",
        ) != QMessageBox.StandardButton.Yes:
            return
        self._chat_repo.delete_conversation(conversation_id)
        if conversation_id == self._conversation_id:
            self.new_chat()
        self._refresh_conversation_list()

    # -- chat history ---------------------------------------------------

    def _load_initial_conversation(self) -> None:
        conversations = []
        try:
            conversations = self._chat_repo.list_conversations()
        except Exception:
            conversations = []
        conversations = [
            c for c in conversations if not c.get("archived")
        ]
        if conversations:
            self._conversation_id = conversations[0]["id"]
            self._sync_brain_context(self._conversation_id)
            self.chat.load_messages(
                self._chat_repo.list_messages(self._conversation_id)
            )
        self._refresh_conversation_list()
        self._update_chat_stack()

    def _refresh_conversation_list(self) -> None:
        try:
            conversations = self._chat_repo.list_conversations()
        except Exception:
            conversations = []
        self.history_page.set_conversations(conversations)

    def _update_chat_stack(self) -> None:
        """Welcome when empty, conversation after first message."""
        self._chat_stack.setCurrentWidget(
            self.chat if self.chat.messages else self.welcome
        )

    def _ensure_conversation(self) -> str:
        if self._conversation_id is None:
            self._conversation_id = self._chat_repo.create_conversation()
            self._sync_brain_context(self._conversation_id)
        return self._conversation_id

    def _store_message(
        self, conversation_id: str | None, role: str, text: str
    ) -> None:
        if not conversation_id:
            return
        try:
            self._chat_repo.add_message(conversation_id, role, text)
        except Exception:
            # History must never break the conversation itself.
            pass
        self._refresh_conversation_list()

    def new_chat(self) -> None:
        self._conversation_id = None
        self._sync_brain_context(None)
        self.chat.clear()
        self._update_chat_stack()
        self._refresh_conversation_list()
        self.input.setFocus()

    def _sync_brain_context(self, conversation_id) -> None:
        planner = getattr(self._engine, "planner", None)
        setter = getattr(planner, "set_context_provider", None)
        if setter is None or self._chat_repo is None:
            return
        if conversation_id:
            setter(
                lambda cid=conversation_id: self._chat_repo.list_messages(cid)
            )
        else:
            setter(lambda: [])

    def open_conversation(self, conversation_id: str) -> None:
        self._conversation_id = conversation_id
        self._sync_brain_context(conversation_id)
        try:
            messages = self._chat_repo.list_messages(conversation_id)
        except Exception:
            messages = []
        self.chat.load_messages(messages)
        self._update_chat_stack()
        self._refresh_conversation_list()
        self.input.setFocus()

    def _on_conversation_clicked(self, item) -> None:
        conversation_id = item.data(Qt.ItemDataRole.UserRole)
        if conversation_id and conversation_id != self._conversation_id:
            self.open_conversation(conversation_id)

    def delete_current_chat(self, confirm: bool = False) -> None:
        if self._conversation_id is None:
            return
        if confirm and QMessageBox.question(
            self, "Delete chat", "Delete this chat from history?"
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            self._chat_repo.delete_conversation(self._conversation_id)
        except Exception:
            pass
        self.new_chat()

    def clear_chat_history(self, confirm: bool = False) -> None:
        if confirm and QMessageBox.question(
            self,
            "Clear history",
            "Delete all stored chats from this laptop?",
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            self._chat_repo.clear_all()
        except Exception:
            pass
        self.new_chat()

    # -- actions -----------------------------------------------------------

    def _submit(self) -> None:
        text = self.input.text().strip()
        attachment = self._attachment
        if not text and attachment is None:
            return
        if not text:
            text = "Please look at this attached file."
        self.input.clear()
        display = text
        if attachment is not None:
            display += f"\n📎 {attachment.name}"
        self.chat.add_message("user", display)
        self._update_chat_stack()
        conversation_id = self._ensure_conversation()
        # Display text only: attachment excerpts are never stored.
        self._store_message(conversation_id, "user", display)
        engine_text = text
        if attachment is not None:
            # The excerpt is included only now, in the message the
            # user chose to send; nothing was uploaded on attach.
            engine_text = text + attachment.context_block()
            self._clear_attachment()
        try:
            task = self._engine.submit(engine_text)
        except Exception:
            # A submission failure must surface in the panel, never
            # crash the window; the command was not run.
            message = (
                "I could not start that command. Nothing was "
                "executed; please try again."
            )
            self.response.show_message("Failed", message)
            self.chat.add_message("vyron", message)
            self._log.addItem("Command could not be started.")
            self._log.scrollToBottom()
            return
        self._current_task_id = task.id
        self._task_conversations[task.id] = conversation_id
        self.response.show_task(task)
        self.monitor.show_task(task)
        self.refresh_tasks()

    # -- attachments / settings / panels (Alpha 0.14) --------------------

    def _pick_attachment(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self, "Attach a file", "",
            "All files (*);;Text files (*.txt *.md *.py *.json *.csv)",
        )
        if path:
            self.attach_file(path)

    def attach_file(self, path: str) -> Attachment:
        """Attach a user-picked file locally; sends nothing yet."""
        attachment = load_attachment(path)
        self._attachment = attachment
        note = "" if attachment.readable else attachment.note
        self.composer.show_attachment(attachment.chip_label, note)
        self._log.addItem(f"Attached: {attachment.name}")
        self._log.scrollToBottom()
        self.input.setFocus()
        return attachment

    def _clear_attachment(self) -> None:
        self._attachment = None
        self.composer.hide_attachment()

    @property
    def attachment(self) -> Attachment | None:
        return self._attachment

    def _toggle_process_panel(self) -> None:
        if self._current_page == "monitor":
            self.show_page("chat")
        else:
            self.show_page("monitor")

    def _open_settings(self) -> None:
        self.show_page("settings")

    def brain_status_text(self) -> str:
        try:
            summary = self._engine.status_summary()
        except Exception:
            return "Brain status unavailable."
        marker = "Brain:"
        if marker in summary:
            return summary[summary.index(marker):].strip()
        return summary.strip()

    def _run_chip(self, command: str) -> None:
        self.input.setText(command)
        self._submit()

    def _refresh_voice_status(self) -> None:
        try:
            ready, text = self._voice.voice_status()
        except Exception:
            ready, text = False, "Voice status unavailable."
        self.voice_status_label.setText(("● " if ready else "● ") + text)
        self.voice_status_label.setProperty("ready", ready)
        self.voice_status_label.style().unpolish(self.voice_status_label)
        self.voice_status_label.style().polish(self.voice_status_label)

    def _set_orb_state(self, state: SessionState) -> None:
        self.orb.set_state(state)
        self.welcome.orb.set_state(state)

    def _set_orb_outcome(self, kind) -> None:
        self.orb.set_outcome(kind)
        self.welcome.orb.set_outcome(kind)

    def _set_state_text(self, text: str) -> None:
        self._state_label.setText(text)
        self._hero_state.setText(text)
        lowered = text.lower()
        active = None
        if lowered.startswith(("thinking", "transcribing")):
            active = "Think"
        elif lowered.startswith("planning"):
            active = "Plan"
        elif lowered.startswith(("working", "executing")):
            active = "Execute"
        for mode, label in self.mode_labels.items():
            label.setObjectName(
                "modePillActive" if mode == active else "modePill"
            )
            label.style().unpolish(label)
            label.style().polish(label)
        if hasattr(self, "ready_label"):
            self.ready_label.setText(
                "●  Ready to assist"
                if lowered in ("standby", "waiting for wake word")
                or lowered.startswith("done")
                else f"●  {text}"
            )

    def _toggle_floating(self) -> None:
        self._floating.setVisible(not self._floating.isVisible())

    def _toggle_log(self) -> None:
        visible = not self._log.isVisible()
        self._log.setVisible(visible)
        self._log_toggle.setText(
            "Activity log  ▾" if visible else "Activity log  ▸"
        )

    # -- voice ---------------------------------------------------------------

    @property
    def voice_controller(self) -> VoiceController:
        return self._voice

    def _toggle_voice(self) -> None:
        self._voice.toggle()

    def _toggle_wake(self) -> None:
        self._voice.set_wake_enabled(not self._voice.wake_enabled)
        self._refresh_wake_ui()

    def _refresh_wake_ui(self) -> None:
        listening, text = self._voice.wake_status()
        self.wake_button.setText(
            "Wake word: On" if self._voice.wake_enabled
            else "Wake word: Off"
        )
        self.wake_button.setProperty("listening", listening)
        self.wake_button.style().unpolish(self.wake_button)
        self.wake_button.style().polish(self.wake_button)
        self.wake_status_label.setText(("● " if listening else "○ ") + text)
        self.wake_status_label.setProperty("ready", listening)
        self.wake_status_label.style().unpolish(self.wake_status_label)
        self.wake_status_label.style().polish(self.wake_status_label)

    def _on_wake_changed(self, enabled: bool, message: str) -> None:
        self._refresh_wake_ui()
        if not enabled and message:
            # Failure/off reason stays visible under the toggle.
            self.wake_status_label.setText("\u25cb " + message)
        self._log.addItem(message)
        self._log.scrollToBottom()

    def _on_voice_notice(self, message: str) -> None:
        if message.startswith(
            ("Downloading", "Download interrupted", "Wake-word model")
        ):
            # Download progress must be visible, not a silent spin.
            self.response.show_message("Wake word", message)
            self._refresh_wake_ui()
            self.wake_status_label.setText("\u25cb " + message)
        elif message.startswith(("Listening.", "Wake word on.")):
            self.response.show_message("Voice", message)
            self._refresh_wake_ui()
        else:
            self.response.show_message("Ready", message)
            self._refresh_wake_ui()
        self._log.addItem(message)
        self._log.scrollToBottom()

    def _toggle_mute(self) -> None:
        self._voice.set_muted(not self._voice.muted)
        self._refresh_mute_button()

    def _refresh_mute_button(self) -> None:
        self.mute_button.setText(
            "Voice replies: Off"
            if self._voice.muted
            else "Voice replies: On"
        )

    def _voice_tick(self) -> None:
        """Update the level bar and stage elapsed text (~10 Hz)."""
        state = self._voice.state
        if state in (VoiceState.RECORDING, VoiceState.WAKE_LISTENING):
            level = self._voice.mic_level()
            # Square-root scale: quiet speech still moves the bar.
            percent = min(100, int(math.sqrt(max(0.0, level)) * 220))
            self.mic_level_bar.setValue(percent)
            hint = ""
            if (
                state is VoiceState.RECORDING
                and level < 0.002
                and self._voice.stage_elapsed() > 2.0
            ):
                hint = " - very quiet, check the microphone"
            self.mic_level_label.setText(
                f"Microphone level: {level:.3f}{hint}"
            )
        elif state is VoiceState.TRANSCRIBING:
            elapsed = int(self._voice.stage_elapsed())
            self._set_state_text(f"Transcribing\u2026 {elapsed}s")
            self.mic_button.setText(f"Transcribing\u2026 {elapsed}s")
            self.mic_level_bar.setValue(0)
            self.mic_level_label.setText(
                "Microphone level: - (transcribing)"
            )
        elif self.mic_level_bar.value() != 0:
            self.mic_level_bar.setValue(0)
            self.mic_level_label.setText("Microphone level: -")

    def _on_voice_state(self, state_value: str) -> None:
        try:
            state = VoiceState(state_value)
        except ValueError:
            return
        if state is VoiceState.WAKE_LISTENING:
            self._set_orb_state(SessionState.WAITING_FOR_WAKE_WORD)
            self._floating.set_state(SessionState.WAITING_FOR_WAKE_WORD)
            self._set_state_text("Waiting for wake word")
            self.mic_button.setText(f"🎙  Speak ({MIC_SHORTCUT})")
            self.mic_button.setEnabled(True)
            self.mic_button.setProperty("listening", False)
        elif state is VoiceState.RECORDING:
            self._set_orb_state(SessionState.LISTENING)
            self._floating.set_state(SessionState.LISTENING)
            self._set_state_text("Listening…")
            self.mic_button.setText("■  Stop listening")
            self.mic_button.setProperty("listening", True)
            self.response.show_message(
                "Listening…",
                "Speak your command in English, Hindi, or Hinglish. "
                "Recording stops by itself when you finish speaking "
                "(or press Stop listening / F9). The command "
                "recording is sent to Groq Whisper for transcription "
                "and then discarded.",
            )
        elif state is VoiceState.TRANSCRIBING:
            # Distinct orb state (Alpha 0.11.1): previously the orb
            # kept the Listening pulse, so transcribing looked
            # exactly like still recording.
            self._set_orb_state(SessionState.THINKING)
            self._floating.set_state(SessionState.THINKING)
            self._set_state_text("Transcribing…")
            self.mic_button.setText("Transcribing…")
            self.mic_button.setEnabled(False)
            self.mic_button.setProperty("listening", False)
            self.response.show_message(
                "Transcribing…", "Turning your speech into a command."
            )
        else:  # IDLE: always clear Listening/Transcribing labels.
            # (Earlier, an error during transcription left the label
            # stuck on "Transcribing…" because the orb was no longer
            # in the listening state.)
            self.mic_button.setText(f"🎙  Speak ({MIC_SHORTCUT})")
            self.mic_button.setEnabled(True)
            self.mic_button.setProperty("listening", False)
            if self.orb.state in (
                SessionState.LISTENING,
                SessionState.WAITING_FOR_WAKE_WORD,
                SessionState.THINKING,
            ):
                self._set_orb_state(SessionState.STANDBY)
                self._floating.set_state(SessionState.STANDBY)
            if self._state_label.text().startswith(
                ("Listening", "Transcribing", "Waiting for wake word")
            ):
                self._set_state_text("Standby")
            self.mic_level_bar.setValue(0)
            self.mic_level_label.setText("Microphone level: -")
        self._refresh_wake_ui()
        # Re-apply the stylesheet so the [listening] property bites.
        self.mic_button.style().unpolish(self.mic_button)
        self.mic_button.style().polish(self.mic_button)

    def _on_transcript(self, text: str) -> None:
        # Show the transcript in the command box, then submit it
        # through exactly the same path as typed text. The monitor
        # header keeps it visible as the current request.
        self.input.setText(text)
        # Alpha 0.13.1: keep what was heard visible, so a misheard
        # transcript is obvious instead of a mysterious wrong reply.
        self.response.show_message(
            "Heard you", f'You said: "{text}"\nThinking…'
        )
        self._log.addItem(f'Heard: "{text}"')
        self._log.scrollToBottom()
        self._last_command_was_voice = True
        self._submit()

    def _on_voice_error(self, message: str) -> None:
        self._refresh_voice_status()
        self.response.show_message("Voice input unavailable", message)
        self.chat.add_message("vyron", message)
        self._store_message(self._conversation_id, "vyron", message)
        self._log.addItem(f"Voice: {message}")
        self._log.scrollToBottom()
        self.mic_button.setText(f"🎙  Speak ({MIC_SHORTCUT})")
        self.mic_button.setEnabled(True)
        if self._voice.state is VoiceState.WAKE_LISTENING:
            self._set_orb_state(SessionState.WAITING_FOR_WAKE_WORD)
            self._floating.set_state(SessionState.WAITING_FOR_WAKE_WORD)
            self._set_state_text("Waiting for wake word")
        elif self.orb.state in (
            SessionState.LISTENING,
            SessionState.WAITING_FOR_WAKE_WORD,
            SessionState.THINKING,
        ):
            self._set_orb_state(SessionState.STANDBY)
            self._floating.set_state(SessionState.STANDBY)
            self._set_state_text("Standby")
        self.mic_level_bar.setValue(0)
        self.mic_level_label.setText("Microphone level: -")
        self._refresh_wake_ui()

    # -- events --------------------------------------------------------------

    def _on_event(self, event: Event) -> None:
        if event.type is EventType.CONFIRMATION_REQUESTED:
            self.show_page("chat")
        if event.type is EventType.SESSION_STATE_CHANGED and event.session_state:
            # While voice owns the orb (wake listening, recording,
            # transcribing), engine session states must not hide
            # the listening indicator.
            if self._voice.state is VoiceState.IDLE:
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
                    self.refresh_tasks()
                    self._apply_outcome(task)
                    if task.id not in self._chat_replied:
                        self._chat_replied.add(task.id)
                        reply = response_body(task).strip()
                        if not reply:
                            reply = response_headline(task)
                        # Attached-file excerpts belong to the
                        # request, never echoed back into chat.
                        task_conversation = (
                            self._task_conversations.pop(task.id, None)
                        )
                        local_only = any(
                            step.tool_name in (
                                "read_current_page",
                                "type_into_page",
                                "send_message",
                            )
                            for step in task.plan_steps
                        )
                        self._store_message(
                            task_conversation,
                            "vyron",
                            "Local-only browser action "
                            "(content not stored)."
                            if local_only
                            else reply,
                        )
                        if task_conversation in (
                            None, self._conversation_id
                        ):
                            self.chat.add_message("vyron", reply)
                            self._update_chat_stack()
                    # Alpha 0.12: short ack in the user's language
                    # ("Ho gaya." / "Done."), then a follow-up
                    # listening window when wake word is on.
                    # Follow-up mic window only after a VOICE command.
                    # After typed commands it stole the microphone
                    # for 5s and made VYRON look unresponsive.
                    followup = (
                        self._voice.wake_enabled
                        and self._last_command_was_voice
                    )
                    self._last_command_was_voice = False
                    if task.interpreted_intent == "chat_reply":
                        # Greetings are answered, not reported:
                        # speak the reply itself, not "Done".
                        self._voice.announce(
                            spoken_chat_reply(response_body(task)),
                            followup=followup,
                        )
                    elif outcome_kind(task) == "done":
                        self._voice.announce(
                            spoken_summary(
                                completion_ack(
                                    self._voice.last_language
                                ),
                                response_body(task),
                            ),
                            followup=followup,
                        )
                    else:
                        self._voice.announce(
                            spoken_summary(
                                response_headline(task),
                                response_body(task),
                            ),
                            followup=followup,
                        )
                    if self._voice.state is VoiceState.WAKE_LISTENING:
                        # Show the outcome briefly, then return the
                        # orb to Waiting for wake word.
                        QTimer.singleShot(4000, self._restore_wake_orb)

    def _apply_session_state(self, state: SessionState) -> None:
        self._set_orb_state(state)
        self._floating.set_state(state)
        # After a task finishes the label keeps showing its outcome
        # (Done/Error/Stopped) until new work starts; the transient
        # reporting/standby states must not wipe it instantly.
        if state is SessionState.THINKING:
            task = (
                self._engine.get_task(self._current_task_id)
                if self._current_task_id else None
            )
            if task is not None and task.status.value == "planning":
                self._set_state_text("Planning…")
            else:
                self._set_state_text(session_state_label(state))
        elif state in (
            SessionState.THINKING,
            SessionState.EXECUTING,
            SessionState.LISTENING,
        ):
            self._set_state_text(session_state_label(state))
        elif self.orb.outcome is None:
            self._set_state_text(session_state_label(state))

    def _restore_wake_orb(self) -> None:
        if self._voice.state is VoiceState.WAKE_LISTENING:
            self._set_orb_state(SessionState.WAITING_FOR_WAKE_WORD)
            self._floating.set_state(SessionState.WAITING_FOR_WAKE_WORD)
            self._set_state_text("Waiting for wake word")
            self._refresh_wake_ui()

    def _apply_outcome(self, task: Task) -> None:
        kind = outcome_kind(task)
        self._set_orb_outcome(kind)
        self._floating.set_outcome(kind)
        self._set_state_text(outcome_label(task))

    # -- inspection helpers (tests) ------------------------------------------

    @property
    def state_label_text(self) -> str:
        return self._state_label.text()

    def log_texts(self) -> list[str]:
        return [self._log.item(i).text() for i in range(self._log.count())]

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt naming
        self._voice.shutdown()
        self._adapter.close()
        self._floating.close()
        super().closeEvent(event)
