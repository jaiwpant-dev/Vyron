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

Alpha 0.10 is a layout-only polish: one calm column (header with orb,
title, state pill and version; command row; tidy voice-controls row;
primary Response panel; prominent confirmation panel when visible;
secondary Execution Monitor; collapsed activity log), consistent
spacing from the theme tokens, and a clear button hierarchy. No
behaviour changes.
"""

from __future__ import annotations

import math

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from vyron import __version__
from vyron.app.confirmation_panel import ConfirmationPanel
from vyron.app.execution_monitor import ExecutionMonitor
from vyron.app.floating_widget import FloatingWidget
from vyron.app.orb import OrbWidget
from vyron.app.qt_adapter import QtEventAdapter
from vyron.app.response_panel import ResponsePanel
from vyron.app.theme import THEME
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
    ) -> None:
        super().__init__()
        self._engine = engine
        self._voice = voice_controller or build_default_voice_controller()
        self._current_task_id: str | None = None
        self._last_command_was_voice = False
        self.setWindowTitle(f"VYRON {__version__}")
        self.setMinimumSize(860, 700)
        self.resize(980, 820)

        self.orb = OrbWidget()
        self._state_label = QLabel("Standby")
        self._state_label.setObjectName("stateLabel")
        self._state_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_label = QLabel("VYRON")
        title_label.setObjectName("appTitle")
        version_label = QLabel(f"Version {__version__}")
        version_label.setObjectName("versionLabel")
        subtitle_label = QLabel("Personal desktop agent")
        subtitle_label.setObjectName("subtitleLabel")
        self._hero_state = QLabel("Standby")
        self._hero_state.setObjectName("heroState")
        self._hero_state.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hero_hint = QLabel(
            "Press Speak and say a command, turn on the wake word "
            "and say 'hey VYRON', or type on the right."
        )
        hero_hint.setObjectName("heroHint")
        hero_hint.setWordWrap(True)
        hero_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.voice_status_label = QLabel("")
        self.voice_status_label.setObjectName("voiceStatus")
        self.voice_status_label.setWordWrap(True)
        self.voice_status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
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
        self.mic_level_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.input = QLineEdit()
        self.input.setPlaceholderText(
            "Type a command — help, status, calculator kholo, "
            "mujhe kuch likhna hai"
        )
        self.input.setObjectName("commandInput")
        self.input.setFixedHeight(THEME.control_height)
        self.input.returnPressed.connect(self._submit)
        send = QPushButton("Send")
        send.setObjectName("sendButton")
        send.setFixedHeight(THEME.control_height)
        send.setMinimumWidth(88)
        send.clicked.connect(self._submit)
        self.mic_button = QPushButton(f"\u25cf  Speak ({MIC_SHORTCUT})")
        self.mic_button.setFixedHeight(52)
        self.mic_button.setMinimumWidth(200)
        self.mic_button.setObjectName("micButton")
        self.mic_button.setToolTip(
            "Push-to-talk: click (or press F9; on some laptops "
            "Fn+F9) and speak your command. Recording stops by "
            "itself when you finish speaking, or click again to "
            "stop now. Only the command recording is sent to Groq "
            "Whisper for transcription."
        )
        self.mic_button.clicked.connect(self._toggle_voice)
        self._mic_shortcut = QShortcut(QKeySequence(MIC_SHORTCUT), self)
        self._mic_shortcut.activated.connect(self._toggle_voice)

        self.wake_button = QPushButton("Wake word: Off")
        self.wake_button.setObjectName("wakeButton")
        self.wake_button.setFixedHeight(40)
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
        self.wake_status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.chip_buttons = []
        for chip_label, chip_command in (
            ("Calculator", "calculator kholo"),
            ("Status", "status"),
            ("Battery", "battery kitni hai"),
            ("Downloads", "downloads kholo"),
            ("YouTube", "youtube kholo"),
            ("Help", "help"),
        ):
            chip = QPushButton(chip_label)
            chip.setObjectName("chipButton")
            chip.setFixedHeight(28)
            chip.clicked.connect(
                lambda _checked=False, cmd=chip_command: self._run_chip(cmd)
            )
            self.chip_buttons.append(chip)

        floating_button = QPushButton("Floating assistant")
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

        # Header: title + subtitle left, state pill + version right.
        title_column = QVBoxLayout()
        title_column.setSpacing(0)
        title_column.addWidget(title_label)
        title_column.addWidget(subtitle_label)
        header = QHBoxLayout()
        header.setSpacing(THEME.spacing_md)
        header.addLayout(title_column)
        header.addStretch(1)
        header.addWidget(version_label)
        header.addWidget(
            self._state_label, alignment=Qt.AlignmentFlag.AlignVCenter
        )

        # Hero panel (left): the orb is the face of VYRON, with the
        # unmissable Speak button and a plain voice-readiness line
        # directly under it.
        hero = QFrame()
        hero.setObjectName("heroPanel")
        hero.setFixedWidth(292)
        hero_layout = QVBoxLayout(hero)
        hero_layout.setContentsMargins(20, 22, 20, 20)
        hero_layout.setSpacing(THEME.spacing_md)
        hero_layout.addWidget(self.orb, alignment=Qt.AlignmentFlag.AlignHCenter)
        hero_layout.addWidget(self._hero_state)
        hero_layout.addWidget(hero_hint)
        hero_layout.addWidget(self.mic_button)
        hero_layout.addWidget(self.mic_level_bar)
        hero_layout.addWidget(self.mic_level_label)
        hero_layout.addWidget(self.voice_status_label)
        hero_layout.addWidget(self.wake_button)
        hero_layout.addWidget(self.wake_status_label)
        hero_layout.addStretch(1)
        hero_layout.addWidget(self.mute_button)
        hero_layout.addWidget(stop_speaking_button)
        hero_layout.addWidget(floating_button)

        command_row = QHBoxLayout()
        command_row.setSpacing(THEME.spacing_sm)
        command_row.addWidget(self.input, stretch=1)
        command_row.addWidget(send)

        chips_row = QHBoxLayout()
        chips_row.setSpacing(THEME.spacing_sm)
        for chip in self.chip_buttons:
            chips_row.addWidget(chip)
        chips_row.addStretch(1)

        log_row = QHBoxLayout()
        log_row.setContentsMargins(0, 0, 0, 0)
        log_row.addWidget(self._log_toggle)
        log_row.addStretch(1)

        right_column = QVBoxLayout()
        right_column.setSpacing(THEME.spacing_md)
        right_column.addLayout(command_row)
        right_column.addLayout(chips_row)
        right_column.addWidget(self.response, stretch=1)
        right_column.addWidget(self.confirmation)
        right_column.addWidget(self.monitor)
        right_column.addLayout(log_row)
        right_column.addWidget(self._log)

        main_row = QHBoxLayout()
        main_row.setSpacing(THEME.spacing_lg)
        main_row.addWidget(hero)
        main_row.addLayout(right_column, stretch=1)

        root = QVBoxLayout()
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(THEME.spacing_md)
        root.addLayout(header)
        root.addLayout(main_row, stretch=1)
        container = QWidget()
        container.setLayout(root)
        self.setCentralWidget(container)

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

    # -- actions -----------------------------------------------------------

    def _submit(self) -> None:
        text = self.input.text().strip()
        if not text:
            return
        self.input.clear()
        try:
            task = self._engine.submit(text)
        except Exception:
            # A submission failure must surface in the panel, never
            # crash the window; the command was not run.
            self.response.show_message(
                "Failed",
                "I could not start that command. Nothing was "
                "executed; please try again.",
            )
            self._log.addItem("Command could not be started.")
            self._log.scrollToBottom()
            return
        self._current_task_id = task.id
        self.response.show_task(task)
        self.monitor.show_task(task)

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

    def _set_state_text(self, text: str) -> None:
        self._state_label.setText(text)
        self._hero_state.setText(text)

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
            self.orb.set_state(SessionState.WAITING_FOR_WAKE_WORD)
            self._floating.set_state(SessionState.WAITING_FOR_WAKE_WORD)
            self._set_state_text("Waiting for wake word")
            self.mic_button.setText(f"●  Speak ({MIC_SHORTCUT})")
            self.mic_button.setEnabled(True)
            self.mic_button.setProperty("listening", False)
        elif state is VoiceState.RECORDING:
            self.orb.set_state(SessionState.LISTENING)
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
            self.orb.set_state(SessionState.THINKING)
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
            self.mic_button.setText(f"●  Speak ({MIC_SHORTCUT})")
            self.mic_button.setEnabled(True)
            self.mic_button.setProperty("listening", False)
            if self.orb.state in (
                SessionState.LISTENING,
                SessionState.WAITING_FOR_WAKE_WORD,
                SessionState.THINKING,
            ):
                self.orb.set_state(SessionState.STANDBY)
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
        self._log.addItem(f"Voice: {message}")
        self._log.scrollToBottom()
        self.mic_button.setText(f"●  Speak ({MIC_SHORTCUT})")
        self.mic_button.setEnabled(True)
        if self._voice.state is VoiceState.WAKE_LISTENING:
            self.orb.set_state(SessionState.WAITING_FOR_WAKE_WORD)
            self._floating.set_state(SessionState.WAITING_FOR_WAKE_WORD)
            self._set_state_text("Waiting for wake word")
        elif self.orb.state in (
            SessionState.LISTENING,
            SessionState.WAITING_FOR_WAKE_WORD,
            SessionState.THINKING,
        ):
            self.orb.set_state(SessionState.STANDBY)
            self._floating.set_state(SessionState.STANDBY)
            self._set_state_text("Standby")
        self.mic_level_bar.setValue(0)
        self.mic_level_label.setText("Microphone level: -")
        self._refresh_wake_ui()

    # -- events --------------------------------------------------------------

    def _on_event(self, event: Event) -> None:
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
                    self._apply_outcome(task)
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
            self._set_state_text(session_state_label(state))
        elif self.orb.outcome is None:
            self._set_state_text(session_state_label(state))

    def _restore_wake_orb(self) -> None:
        if self._voice.state is VoiceState.WAKE_LISTENING:
            self.orb.set_state(SessionState.WAITING_FOR_WAKE_WORD)
            self._floating.set_state(SessionState.WAITING_FOR_WAKE_WORD)
            self._set_state_text("Waiting for wake word")
            self._refresh_wake_ui()

    def _apply_outcome(self, task: Task) -> None:
        kind = outcome_kind(task)
        self.orb.set_outcome(kind)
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
