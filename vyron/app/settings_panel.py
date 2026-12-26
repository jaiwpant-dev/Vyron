"""Settings page (Alpha 0.15): only implemented settings, persisted.

Voice language, wake word, spoken replies, speech engine, appearance
(light/dark), floating assistant, and honest brain/voice status.
Every control applies immediately and is saved to local preferences
through the window, so choices survive restarts. Keys are never
shown here.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


class SettingsPage(QWidget):
    def __init__(self, window, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._window = window
        self.setObjectName("settingsPage")

        title = QLabel("Settings")
        title.setObjectName("settingsTitle")
        subtitle = QLabel(
            "Changes apply immediately and are saved on this device. "
            "Keys are never shown here; use the setup helper in the "
            "terminal to change them."
        )
        subtitle.setObjectName("settingsHint")
        subtitle.setWordWrap(True)

        self.theme_combo = QComboBox()
        self.theme_combo.setObjectName("settingsCombo")
        self.theme_combo.addItem("Light", "light")
        self.theme_combo.addItem("Dark", "dark")

        self.language_combo = QComboBox()
        self.language_combo.setObjectName("settingsCombo")
        self.language_combo.addItem("Auto (match my language)", "auto")
        self.language_combo.addItem("Hindi / Hinglish", "hi")
        self.language_combo.addItem("English", "en")

        self.wake_checkbox = QCheckBox(
            "Wake word ('hey VYRON', on-device)"
        )
        self.wake_checkbox.setObjectName("settingsCheck")
        self.voice_replies_checkbox = QCheckBox("Spoken replies")
        self.voice_replies_checkbox.setObjectName("settingsCheck")
        self.floating_checkbox = QCheckBox("Floating assistant")
        self.floating_checkbox.setObjectName("settingsCheck")

        self.tts_combo = QComboBox()
        self.tts_combo.setObjectName("settingsCombo")
        self.tts_combo.addItem(
            "Neural Hindi/English (online, offline fallback)",
            "edge",
        )
        self.tts_combo.addItem("Windows voices (fully offline)", "sapi")

        self.brain_label = QLabel("")
        self.brain_label.setObjectName("settingsValue")
        self.brain_label.setWordWrap(True)
        self.voice_label = QLabel("")
        self.voice_label.setObjectName("settingsValue")
        self.voice_label.setWordWrap(True)
        self.model_label = QLabel(
            "VYRON-1.0 is a placeholder name; the actual brain "
            "provider is shown above."
        )
        self.model_label.setObjectName("settingsValue")
        self.model_label.setWordWrap(True)

        for combo in (
            self.theme_combo, self.language_combo, self.tts_combo
        ):
            combo.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy
                .AdjustToMinimumContentsLengthWithIcon
            )
            combo.setMinimumContentsLength(12)
            combo.setSizePolicy(
                QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.Fixed,
            )
        for label in (
            self.brain_label, self.voice_label, self.model_label
        ):
            label.setSizePolicy(
                QSizePolicy.Policy.Ignored,
                QSizePolicy.Policy.Preferred,
            )
            label.setMinimumWidth(0)
        card = QFrame()
        card.setObjectName("card")
        form = QFormLayout(card)
        form.setContentsMargins(22, 20, 22, 20)
        form.setSpacing(14)
        form.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow
        )
        form.addRow("Appearance", self.theme_combo)
        form.addRow("Voice language", self.language_combo)
        form.addRow("Speech engine", self.tts_combo)
        form.addRow("", self.wake_checkbox)
        form.addRow("", self.voice_replies_checkbox)
        form.addRow("", self.floating_checkbox)
        form.addRow("Brain", self.brain_label)
        form.addRow("Voice input", self.voice_label)
        form.addRow("Model", self.model_label)

        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(12)
        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addWidget(card)
        layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(inner)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        self.theme_combo.currentIndexChanged.connect(self._apply_theme)
        self.language_combo.currentIndexChanged.connect(
            self._apply_language
        )
        self.tts_combo.currentIndexChanged.connect(self._apply_tts)
        self.wake_checkbox.toggled.connect(self._apply_wake)
        self.voice_replies_checkbox.toggled.connect(
            self._apply_voice_replies
        )
        self.floating_checkbox.toggled.connect(self._apply_floating)
        self.refresh()

    # -- state -----------------------------------------------------------

    def refresh(self) -> None:
        voice = self._window.voice_controller
        widgets = (
            self.theme_combo, self.language_combo, self.tts_combo,
            self.wake_checkbox, self.voice_replies_checkbox,
            self.floating_checkbox,
        )
        for widget in widgets:
            widget.blockSignals(True)
        try:
            index = self.theme_combo.findData(
                getattr(self._window, "theme_name", "light")
            )
            self.theme_combo.setCurrentIndex(max(0, index))
            index = self.language_combo.findData(
                getattr(voice, "voice_language", "auto")
            )
            self.language_combo.setCurrentIndex(max(0, index))
            index = self.tts_combo.findData(
                getattr(voice, "tts_engine", "edge")
            )
            self.tts_combo.setCurrentIndex(max(0, index))
            self.wake_checkbox.setChecked(bool(voice.wake_enabled))
            self.voice_replies_checkbox.setChecked(not voice.muted)
            floating = getattr(self._window, "_floating", None)
            self.floating_checkbox.setChecked(
                bool(floating is not None and floating.isVisible())
            )
        finally:
            for widget in widgets:
                widget.blockSignals(False)
        try:
            self.brain_label.setText(self._window.brain_status_text())
        except Exception:
            self.brain_label.setText("Brain status unavailable.")
        try:
            _ready, text = voice.voice_status()
            self.voice_label.setText(text)
        except Exception:
            self.voice_label.setText("Voice status unavailable.")

    # -- apply + persist ---------------------------------------------------

    def _save(self, key: str, value: str) -> None:
        saver = getattr(self._window, "save_preference", None)
        if callable(saver):
            saver(key, value)

    def _apply_theme(self) -> None:
        name = self.theme_combo.currentData()
        setter = getattr(self._window, "set_theme", None)
        if callable(setter):
            setter(name)

    def _apply_language(self) -> None:
        voice = self._window.voice_controller
        setter = getattr(voice, "set_voice_language", None)
        if callable(setter):
            setter(self.language_combo.currentData())
        self._save("voice_language", self.language_combo.currentData())

    def _apply_tts(self) -> None:
        voice = self._window.voice_controller
        setter = getattr(voice, "set_tts_engine", None)
        if callable(setter):
            setter(self.tts_combo.currentData())
        self._save("tts_engine", self.tts_combo.currentData())

    def _apply_wake(self, enabled: bool) -> None:
        voice = self._window.voice_controller
        if bool(voice.wake_enabled) != bool(enabled):
            voice.set_wake_enabled(bool(enabled))
        self._window._refresh_wake_ui()
        self._save("wake_enabled", "1" if enabled else "0")

    def _apply_voice_replies(self, enabled: bool) -> None:
        self._window.voice_controller.set_muted(not enabled)
        self._window._refresh_mute_button()
        self._save("spoken_replies", "1" if enabled else "0")

    def _apply_floating(self, enabled: bool) -> None:
        floating = getattr(self._window, "_floating", None)
        if floating is not None:
            floating.setVisible(bool(enabled))


# Backwards-compatible name (Alpha 0.14 dialog became a page).
SettingsDialog = SettingsPage
