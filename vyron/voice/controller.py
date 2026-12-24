"""Push-to-talk voice controller (Alpha 0.8).

State machine: idle -> recording -> transcribing -> idle. Clicking
the microphone button (or pressing F9) starts recording; clicking
again stops and transcribes; recording also auto-stops after
``max_seconds`` (30 by default) so the microphone can never be left
open. Transcription runs on a worker thread - the UI never blocks.

The transcript is handed to the UI through ``on_transcript``, which
submits it through exactly the same engine path as typed text, so
the deterministic router, brain fallback, allowlist, and
confirmation gates all apply unchanged to spoken commands.

Every failure (no Groq key, no microphone, transcription error) is
reported through ``on_error`` with a plain-language message and the
controller returns to idle. Voice problems never crash VYRON and
never block typed commands. Audio exists only in memory and is
discarded after transcription.
"""

from __future__ import annotations

import threading
from enum import Enum
from typing import Callable, Optional

from vyron.voice.recorder import Recorder, RecordingError, SoundDeviceRecorder
from vyron.voice.stt import GroqWhisperSTT, SpeechToText, SttError
from vyron.voice.tts import TextToSpeech, WindowsSpeechTTS

# A WAV header is 44 bytes; anything at/below ~0.2s of 16 kHz mono
# audio cannot contain a command.
_MIN_WAV_BYTES = 44 + 16000 * 2 // 5


class VoiceState(str, Enum):
    IDLE = "idle"
    RECORDING = "recording"
    TRANSCRIBING = "transcribing"


class VoiceController:
    """Owns recording, transcription, and spoken replies."""

    def __init__(
        self,
        recorder: Recorder,
        stt: SpeechToText,
        tts: Optional[TextToSpeech] = None,
        max_seconds: float = 30.0,
        muted: bool = False,
        timer_factory: Callable = threading.Timer,
    ) -> None:
        self._recorder = recorder
        self._stt = stt
        self._tts = tts
        self._max_seconds = max(1.0, float(max_seconds))
        self._timer_factory = timer_factory
        self.muted = muted
        self._state = VoiceState.IDLE
        self._lock = threading.Lock()
        self._timer: Optional[threading.Timer] = None
        self._worker: Optional[threading.Thread] = None
        # UI callbacks; assigned by the window. Called from worker
        # threads, so the UI must marshal them onto its own thread
        # (MainWindow does this with Qt signals).
        self.on_state_change: Callable[[VoiceState], None] = lambda s: None
        self.on_transcript: Callable[[str], None] = lambda t: None
        self.on_error: Callable[[str], None] = lambda m: None

    @property
    def state(self) -> VoiceState:
        return self._state

    @property
    def max_seconds(self) -> float:
        return self._max_seconds

    def voice_status(self) -> tuple[bool, str]:
        """(ready, plain status line) for the UI; never raises.

        Checked before the user ever clicks, so a missing package,
        microphone, or Groq key is visible up front instead of
        looking like voice silently does nothing.
        """
        try:
            if not self._stt.available():
                return False, (
                    "Voice not ready: no Groq API key. Fix: run "
                    "'.venv\\Scripts\\python.exe -m "
                    "vyron.setup_brain --groq', then restart VYRON."
                )
        except Exception:
            return False, "Voice not ready: transcription check failed."
        availability = getattr(self._recorder, "availability", None)
        if callable(availability):
            try:
                ready, reason = availability()
            except Exception:
                return False, "Voice not ready: microphone check failed."
            if not ready:
                return False, f"Voice not ready: {reason}"
        return True, (
            "Voice ready - press Speak, say your command, press "
            "Stop listening."
        )

    def _set_state(self, state: VoiceState) -> None:
        self._state = state
        try:
            self.on_state_change(state)
        except Exception:
            pass  # A broken UI callback must not break voice state.

    def _fail(self, message: str) -> None:
        try:
            self.on_error(message)
        except Exception:
            pass

    # -- recording ---------------------------------------------------------

    def toggle(self) -> bool:
        """Microphone button / F9: start, or stop and transcribe."""
        if self._state is VoiceState.RECORDING:
            return self.stop_recording()
        if self._state is VoiceState.IDLE:
            return self.start_recording()
        return False  # Already transcribing; ignore extra clicks.

    def start_recording(self) -> bool:
        with self._lock:
            if self._state is not VoiceState.IDLE:
                return False
            try:
                stt_available = bool(self._stt.available())
            except Exception:
                stt_available = False
            if not stt_available:
                # Do not open the microphone when transcription
                # cannot possibly succeed.
                self._fail(
                    "Voice input needs a free Groq API key (the same "
                    "key the Groq brain uses). Add one with "
                    "'.venv\\Scripts\\python.exe -m vyron.setup_brain --groq' and restart "
                    "VYRON. Typed commands still work."
                )
                return False
            try:
                self._recorder.start()
            except RecordingError as exc:
                self._fail(str(exc))
                return False
            except Exception:
                self._fail(
                    "I could not open the microphone. Typed commands "
                    "still work."
                )
                return False
            self._set_state(VoiceState.RECORDING)
            try:
                timer = self._timer_factory(
                    self._max_seconds, self._auto_stop
                )
                timer.daemon = True
                self._timer = timer
                timer.start()
            except Exception:
                # Without the auto-stop timer the microphone could
                # be left open: stop recording and fail honestly
                # instead of crashing the UI callback.
                self._timer = None
                try:
                    self._recorder.stop()
                except Exception:
                    pass
                self._set_state(VoiceState.IDLE)
                self._fail(
                    "I could not start voice recording safely. "
                    "Typed commands still work."
                )
                return False
            return True

    def _auto_stop(self) -> None:
        self.stop_recording()

    def stop_recording(self) -> bool:
        with self._lock:
            if self._state is not VoiceState.RECORDING:
                return False
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._set_state(VoiceState.TRANSCRIBING)
            worker = threading.Thread(
                target=self._transcribe_worker, daemon=True
            )
            self._worker = worker
            worker.start()
            return True

    def _transcribe_worker(self) -> None:
        transcript: Optional[str] = None
        try:
            audio_wav = self._recorder.stop()
            if len(audio_wav) <= _MIN_WAV_BYTES:
                self._fail(
                    "I did not hear anything. Press the microphone "
                    "button, speak, then press it again to stop - or "
                    "type the command."
                )
            else:
                transcript = self._stt.transcribe(audio_wav)
        except SttError as exc:
            self._fail(exc.user_message)
        except RecordingError as exc:
            self._fail(str(exc))
        except Exception:
            self._fail(
                "Voice input failed unexpectedly. Typed commands "
                "still work."
            )
        finally:
            # Back to idle before submitting, so the listening UI
            # clears and the normal task states take over.
            with self._lock:
                self._set_state(VoiceState.IDLE)
        if transcript:
            try:
                self.on_transcript(transcript)
            except Exception:
                pass

    def wait_idle(self, timeout: float = 5.0) -> bool:
        """Block until idle (tests and shutdown)."""
        worker = self._worker
        if worker is not None:
            worker.join(timeout)
        return self._state is VoiceState.IDLE

    # -- spoken replies ------------------------------------------------------

    def announce(self, text: str) -> bool:
        """Speak a short reply summary unless muted/unavailable."""
        if self.muted or self._tts is None or not text.strip():
            return False
        try:
            return bool(self._tts.speak(text))
        except Exception:
            return False

    def stop_speaking(self) -> None:
        if self._tts is not None:
            try:
                self._tts.stop()
            except Exception:
                pass

    def set_muted(self, muted: bool) -> None:
        self.muted = muted
        if muted:
            self.stop_speaking()

    def shutdown(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if self._state is VoiceState.RECORDING:
            try:
                self._recorder.stop()
            except Exception:
                pass
            with self._lock:
                self._set_state(VoiceState.IDLE)
        self.stop_speaking()


def build_default_voice_controller(settings=None) -> VoiceController:
    """Real wiring: sounddevice mic, Groq Whisper, Windows voices.

    The Groq key comes from the existing environment/.env secret
    loader; with no key the controller still builds and reports the
    missing key honestly when the microphone button is pressed.
    """
    from vyron.config.secrets import get_secret
    from vyron.config.settings import Settings

    settings = settings or Settings.from_env()
    return VoiceController(
        recorder=SoundDeviceRecorder(),
        stt=GroqWhisperSTT(
            get_secret("GROQ_API_KEY"), model=settings.stt_model
        ),
        tts=WindowsSpeechTTS(),
        max_seconds=settings.voice_max_seconds,
        muted=not settings.tts_enabled,
    )
