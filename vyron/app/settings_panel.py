"""Settings dialog (Alpha 0.14).

One place for the choices that used to be scattered or env-only:
voice language (Auto / Hindi / English), wake word on/off, spoken
replies on/off, speech engine (neural online voices with offline
fallback, or fully offline Windows voices), and the brain status.
Every control applies immediately; there is no separate Save step
to forget.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class SettingsDialog(QDialog):
    def __init__(self, window, parent: QWidget | None = None) -> None:
        super().__init__(parent or window)
        self._window = window
        self.setObjectName("settingsDialog")
        self.setWindowTitle("VYRON Settings")
        self.setMinimumWidth(420)

        title = QLabel("Settings")
        title.setObjectName("settingsTitle")
        subtitle = QLabel(
            "Changes apply immediately. Keys are never shown here; "
            "use the setup helper in the terminal to change them."
        )
        subtitle.setObjectName("settingsHint")
        subtitle.setWordWrap(True)

        self.language_combo = QComboBox()
        self.language_combo.setObjectName("settingsCombo")
        self.language_combo.addItem("Auto (match my language)", "auto")
        self.language_combo.addItem("Hindi / Hinglish", "hi")
        self.language_combo.addItem("English", "en")

        self.wake_checkbox = QCheckBox(
            "Wake word — listen for 'hey VYRON' on this device"
        )
        self.wake_checkbox.setObjectName("settingsCheck")

        self.voice_replies_checkbox = QCheckBox("Spoken replies")
        self.voice_replies_checkbox.setObjectName("settingsCheck")

        self.tts_combo = QComboBox()
        self.tts_combo.setObjectName("settingsCombo")
        self.tts_combo.addItem(
            "Neural Hindi/Indian-English voices (online, "
            "offline fallback)", "edge",
        )
        self.tts_combo.addItem(
            "Windows voices (fully offline)", "sapi",
        )

        self.brain_label = QLabel("")
        self.brain_label.setObjectName("settingsValue")
        self.brain_label.setWordWrap(True)
        self.voice_label = QLabel("")
        self.voice_label.setObjectName("settingsValue")
        self.voice_label.setWordWrap(True)

        form = QFormLayout()
        form.setSpacing(12)
        form.addRow("Voice language", self.language_combo)
        form.addRow("Speech engine", self.tts_combo)
        form.addRow("", self.wake_checkbox)
        form.addRow("", self.voice_replies_checkbox)
        form.addRow("Brain", self.brain_label)
        form.addRow("Voice input", self.voice_label)

        close_button = QPushButton("Done")
        close_button.setObjectName("sendButton")
        close_button.clicked.connect(self.accept)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addLayout(form)
        layout.addWidget(close_button)

        self.language_combo.currentIndexChanged.connect(
            self._apply_language
        )
        self.tts_combo.currentIndexChanged.connect(self._apply_tts)
        self.wake_checkbox.toggled.connect(self._apply_wake)
        self.voice_replies_checkbox.toggled.connect(
            self._apply_voice_replies
        )
        self.refresh()

    # -- state -----------------------------------------------------------

    def refresh(self) -> None:
        voice = self._window.voice_controller
        for widget in (
            self.language_combo, self.tts_combo,
            self.wake_checkbox, self.voice_replies_checkbox,
        ):
            widget.blockSignals(True)
        try:
            language = getattr(voice, "voice_language", "auto")
            index = self.language_combo.findData(language)
            self.language_combo.setCurrentIndex(max(0, index))
            engine = getattr(voice, "tts_engine", "edge")
            index = self.tts_combo.findData(engine)
            self.tts_combo.setCurrentIndex(max(0, index))
            self.wake_checkbox.setChecked(bool(voice.wake_enabled))
            self.voice_replies_checkbox.setChecked(not voice.muted)
        finally:
            for widget in (
                self.language_combo, self.tts_combo,
                self.wake_checkbox, self.voice_replies_checkbox,
            ):
                widget.blockSignals(False)
        try:
            self.brain_label.setText(
                self._window.brain_status_text()
            )
        except Exception:
            self.brain_label.setText("Brain status unavailable.")
        try:
            _ready, text = voice.voice_status()
            self.voice_label.setText(text)
        except Exception:
            self.voice_label.setText("Voice status unavailable.")

    # -- apply -------------------------------------------------------------

    def _apply_language(self) -> None:
        voice = self._window.voice_controller
        setter = getattr(voice, "set_voice_language", None)
        if callable(setter):
            setter(self.language_combo.currentData())

    def _apply_tts(self) -> None:
        voice = self._window.voice_controller
        setter = getattr(voice, "set_tts_engine", None)
        if callable(setter):
            setter(self.tts_combo.currentData())

    def _apply_wake(self, enabled: bool) -> None:
        voice = self._window.voice_controller
        if bool(voice.wake_enabled) != bool(enabled):
            voice.set_wake_enabled(bool(enabled))
        self._window._refresh_wake_ui()

    def _apply_voice_replies(self, enabled: bool) -> None:
        voice = self._window.voice_controller
        voice.set_muted(not enabled)
        self._window._refresh_mute_button()
