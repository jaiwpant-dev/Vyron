"""Voice controller: push-to-talk + local wake word (Alpha 0.11).

State machine: idle -> recording -> transcribing -> idle, plus
wake_listening when the user has turned the local "hey VYRON" wake
word on. Wake listening is off by default (privacy): standby audio
is processed on-device by the wake detector and discarded; only a
command recorded after a detection (or a push-to-talk press) is sent
to Groq Whisper, through exactly the same engine path as typed text.

Anti-stuck design (Alpha 0.11, after reports of VYRON hanging):
- Recording ends by itself: silence after speech stops it, a
  no-speech timeout cancels it, and the hard ``max_seconds`` cap
  remains. The user never has to press Stop for VYRON to recover.
- Transcription has a watchdog. If the recorder or the network
  hangs past ``transcribe_timeout``, the controller returns to
  Ready (or wake listening) with an honest message and any late
  result is discarded instead of acting on a stale command.
- Spoken replies are short (see ``spoken_summary``), announced on a
  worker thread so the UI never blocks spawning speech, and the
  synthesiser itself has a hard time cap.
- Every failure returns to idle/wake-listening; voice problems never
  crash VYRON and never block typed commands.
"""

from __future__ import annotations

import threading
import time
from enum import Enum
from typing import Callable, Optional

from vyron.voice.recorder import Recorder, RecordingError, SoundDeviceRecorder
from vyron.voice.stt import (GroqWhisperSTT, SpeechToText, SttError,
                             looks_garbled)
from vyron.voice.tts import (TextToSpeech, WindowsSpeechTTS,
                             detect_language, wake_ack)
from vyron.voice.wake_word import WakeWordDetector, WakeWordError

# A WAV header is 44 bytes; anything at/below ~0.2s of 16 kHz mono
# audio cannot contain a command.
_MIN_WAV_BYTES = 44 + 16000 * 2 // 5
# RMS level (0..1) that counts as speech before calibration, and
# the bounds for the adaptive threshold (Alpha 0.11.1). A fixed
# threshold failed both ways on real laptops: a quiet microphone
# never reached it (recording cancelled as "no speech") and a
# noisy room never fell below it (recording ran to the hard cap).
_SPEECH_RMS = 0.012
_MIN_SPEECH_RMS = 0.004
_MAX_SPEECH_RMS = 0.05
_CALIBRATION_SECONDS = 0.5


def adaptive_speech_threshold(noise_floor: float) -> float:
    """Speech threshold from the measured room noise floor.

    Three times the floor, bounded so a silent room still hears a
    quiet voice and a loud room does not demand shouting.
    """
    return min(
        _MAX_SPEECH_RMS,
        max(_MIN_SPEECH_RMS, noise_floor * 3.0),
    )


class VoiceState(str, Enum):
    IDLE = "idle"
    WAKE_LISTENING = "wake_listening"
    RECORDING = "recording"
    TRANSCRIBING = "transcribing"


class VoiceController:
    """Owns recording, transcription, wake listening, spoken replies."""

    def __init__(
        self,
        recorder: Recorder,
        stt: SpeechToText,
        tts: Optional[TextToSpeech] = None,
        max_seconds: float = 30.0,
        muted: bool = False,
        timer_factory: Callable = threading.Timer,
        wake_detector: Optional[WakeWordDetector] = None,
        transcribe_timeout: float = 22.0,
        silence_seconds: float = 1.4,
        wake_no_speech_seconds: float = 8.0,
        push_no_speech_seconds: float = 15.0,
        wake_cooldown_seconds: float = 2.5,
        wake_reply_delay: float = 0.35,
        wake_start_timeout: float = 240.0,
        clock: Callable[[], float] = time.monotonic,
        followup_seconds: float = 5.0,
        ack_sound: Optional[Callable[[], None]] = None,
    ) -> None:
        self._recorder = recorder
        self._stt = stt
        self._tts = tts
        self._max_seconds = max(1.0, float(max_seconds))
        self._timer_factory = timer_factory
        self._wake_detector = wake_detector
        self._transcribe_timeout = max(1.0, float(transcribe_timeout))
        self._silence_seconds = max(0.3, float(silence_seconds))
        self._wake_no_speech = max(1.0, float(wake_no_speech_seconds))
        self._push_no_speech = max(1.0, float(push_no_speech_seconds))
        self._wake_cooldown = max(0.0, float(wake_cooldown_seconds))
        self._wake_start_timeout = max(1.0, float(wake_start_timeout))
        self._wake_reply_delay = max(0.0, float(wake_reply_delay))
        self._clock = clock
        self._followup_seconds = max(1.0, float(followup_seconds))
        self._ack_sound = ack_sound
        self._ack_index = 0
        self.last_language = "en"
        # Settings (Alpha 0.14): auto/hi/en voice language and the
        # speech engine preference, applied immediately from UI.
        self.voice_language = "auto"
        self.tts_engine = (
            "sapi" if isinstance(tts, WindowsSpeechTTS) else "edge"
        )
        self._followup_recording = False
        self.muted = muted
        self._state = VoiceState.IDLE
        self._lock = threading.Lock()
        self._timer = None            # recording hard cap
        self._watchdog = None         # transcription watchdog
        self._pending_timer = None    # delayed wake recording start
        self._worker: Optional[threading.Thread] = None
        self._announce_worker: Optional[threading.Thread] = None
        self._announce_lock = threading.Lock()
        self._generation = 0          # invalidates late results
        self._wake_enabled = False
        self._wake_starting = False
        self._wake_initiated = False
        self._pending_wake_recording = False
        self._last_detection = -1e18
        self._silence_stop = threading.Event()
        self._state_since = clock()
        self._wake_start_timer = None
        self._wake_start_generation = 0
        # Adaptive silence detection state (for UI/tests).
        self.noise_floor = 0.0
        self.speech_threshold = _SPEECH_RMS
        # UI callbacks; assigned by the window. Called from worker
        # threads, so the UI must marshal them onto its own thread
        # (MainWindow does this with Qt signals).
        self.on_state_change: Callable[[VoiceState], None] = lambda s: None
        self.on_transcript: Callable[[str], None] = lambda t: None
        self.on_error: Callable[[str], None] = lambda m: None
        self.on_notice: Callable[[str], None] = lambda m: None
        self.on_wake_change: Callable[[bool, str], None] = (
            lambda enabled, message: None
        )
        # A detector that stops by itself (repeated audio failures)
        # reports here so the UI leaves WAKE_LISTENING with the
        # reason in the panel; Speak keeps working.
        if wake_detector is not None:
            try:
                wake_detector.on_error = self._on_detector_failure
            except Exception:
                pass

    @property
    def state(self) -> VoiceState:
        return self._state

    @property
    def max_seconds(self) -> float:
        return self._max_seconds

    @property
    def wake_enabled(self) -> bool:
        return self._wake_enabled

    @property
    def wake_available(self) -> bool:
        return self._wake_detector is not None

    def mic_level(self) -> float:
        """Current microphone RMS level (0..1) for the UI meter."""
        try:
            if self._state is VoiceState.RECORDING:
                recent = getattr(self._recorder, "recent_rms", None)
                return float(recent()) if callable(recent) else 0.0
            if self._state is VoiceState.WAKE_LISTENING:
                recent = getattr(self._wake_detector, "recent_rms", None)
                return float(recent()) if callable(recent) else 0.0
        except Exception:
            return 0.0
        return 0.0

    def stage_elapsed(self) -> float:
        """Seconds spent in the current voice state."""
        return max(0.0, self._clock() - self._state_since)

    # -- status --------------------------------------------------------------

    def voice_status(self) -> tuple[bool, str]:
        """(ready, plain status line) for the UI; never raises."""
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
            "Voice ready - press Speak, say your command, and it "
            "stops by itself when you finish."
        )

    def wake_status(self) -> tuple[bool, str]:
        """(listening, plain status line) for the wake indicator."""
        if self._state is VoiceState.WAKE_LISTENING:
            return True, (
                "Listening for 'hey VYRON' on this device only. "
                "Standby audio never leaves the laptop."
            )
        if self._wake_enabled and self._wake_starting:
            return False, "Starting wake-word listening..."
        if self._wake_enabled:
            return False, (
                "Wake word on; it resumes listening after this "
                "command."
            )
        return False, (
            "Wake word off - microphone closed. Turn it on to say "
            "'hey VYRON' hands-free."
        )

    # -- internal helpers ------------------------------------------------------

    def _set_state(self, state: VoiceState) -> None:
        self._state = state
        self._state_since = self._clock()
        try:
            self.on_state_change(state)
        except Exception:
            pass  # A broken UI callback must not break voice state.

    def _fail(self, message: str) -> None:
        try:
            self.on_error(message)
        except Exception:
            pass

    def _notice(self, message: str) -> None:
        try:
            self.on_notice(message)
        except Exception:
            pass

    def _wake_changed(self, message: str) -> None:
        try:
            self.on_wake_change(self._wake_enabled, message)
        except Exception:
            pass

    def _make_timer(self, interval, function):
        timer = self._timer_factory(interval, function)
        timer.daemon = True
        timer.start()
        return timer

    @staticmethod
    def _cancel(timer) -> None:
        if timer is not None:
            try:
                timer.cancel()
            except Exception:
                pass

    def _stt_available(self) -> bool:
        try:
            return bool(self._stt.available())
        except Exception:
            return False

    # -- wake word -------------------------------------------------------------

    def set_wake_enabled(self, enabled: bool) -> bool:
        """Turn local wake listening on/off. Never blocks the UI.

        Starting may download the model once, so it runs on a worker
        thread; the result arrives via ``on_wake_change`` and the
        state change to WAKE_LISTENING. Returns False only when the
        request is refused immediately (no detector / no Groq key).
        """
        if not enabled:
            self._wake_enabled = False
            self._stop_detector()
            with self._lock:
                if self._state is VoiceState.WAKE_LISTENING:
                    self._set_state(VoiceState.IDLE)
                elif self._pending_wake_recording:
                    self._cancel_pending_locked()
                    self._set_state(VoiceState.IDLE)
            self._wake_changed("Wake word off. Microphone closed.")
            return True
        if self._wake_detector is None:
            self._fail(
                "Wake-word listening is not available in this "
                "build. Push-to-talk (Speak / F9) still works."
            )
            return False
        if not self._stt_available():
            # Do not listen for a wake word whose command could not
            # be transcribed afterwards.
            self._fail(
                "Wake-word commands need a free Groq API key for "
                "transcription. Add one with "
                "'.venv\\Scripts\\python.exe -m vyron.setup_brain "
                "--groq' and restart VYRON. Typed commands still "
                "work."
            )
            return False
        self._wake_enabled = True
        # Pre-warm speech so the wake ack starts instantly.
        warm = getattr(self._tts, "warm_up", None)
        if callable(warm):
            try:
                warm()
            except Exception:
                pass
        self._wake_changed("Starting wake-word listening...")
        if self._state in (VoiceState.IDLE, VoiceState.WAKE_LISTENING):
            self._start_detector_async()
        # If a command is in flight, listening starts when it ends.
        return True

    def _on_detector_failure(self, message: str) -> None:
        """Detector stopped by itself: leave WAKE_LISTENING honestly."""
        self._wake_enabled = False
        with self._lock:
            if self._state is VoiceState.WAKE_LISTENING:
                self._set_state(VoiceState.IDLE)
        self._fail(message)
        self._wake_changed(message)

    def _wake_start_watchdog(self, generation: int) -> None:
        if generation != self._wake_start_generation:
            return
        if not self._wake_starting or not self._wake_enabled:
            return
        # Hard timeout: model download / engine start must never
        # leave the orb spinning with no explanation. The start
        # thread may still finish later; its result is discarded
        # (generation check) and the microphone closed again.
        self._wake_start_generation += 1
        self._wake_enabled = False
        with self._lock:
            if self._state is VoiceState.WAKE_LISTENING:
                self._set_state(VoiceState.IDLE)
        message = (
            "Wake-word listening took too long to start, so I "
            "stopped waiting. Check your internet connection "
            "(the model downloads once) and turn the wake word "
            "on again. Push-to-talk (Speak / F9) still works."
        )
        self._fail(message)
        self._wake_changed(message)

    def _start_detector_async(self) -> None:
        if self._wake_detector is None or self._wake_starting:
            return
        if getattr(self._wake_detector, "is_running", False):
            with self._lock:
                if self._wake_enabled and self._state is VoiceState.IDLE:
                    self._set_state(VoiceState.WAKE_LISTENING)
            return
        self._wake_starting = True
        self._wake_start_generation += 1
        generation = self._wake_start_generation
        try:
            self._wake_start_timer = self._make_timer(
                self._wake_start_timeout,
                lambda: self._wake_start_watchdog(generation),
            )
        except Exception:
            self._wake_start_timer = None

        def run() -> None:
            error = None
            try:
                self._wake_detector.start(self._on_wake_detected)
            except WakeWordError as exc:
                error = str(exc)
            except Exception:
                error = (
                    "Wake-word listening could not start. "
                    "Push-to-talk (Speak / F9) still works."
                )
            self._wake_starting = False
            self._cancel(self._wake_start_timer)
            self._wake_start_timer = None
            if generation != self._wake_start_generation:
                # Timed out (or superseded) while starting: close
                # the microphone again; retry if re-enabled since.
                self._stop_detector()
                if self._wake_enabled:
                    self._start_detector_async()
                return
            if error is not None:
                self._wake_enabled = False
                with self._lock:
                    if self._state is VoiceState.WAKE_LISTENING:
                        self._set_state(VoiceState.IDLE)
                self._fail(error)
                self._wake_changed(error)
                return
            if not self._wake_enabled:
                # Turned off while starting (e.g. model download):
                # close the microphone again immediately.
                self._stop_detector()
                return
            with self._lock:
                if self._state is VoiceState.IDLE:
                    self._set_state(VoiceState.WAKE_LISTENING)
            opened = getattr(self._wake_detector, "open_result", None)
            if opened is not None and opened.sample_rate != 16000:
                self._notice(
                    "Wake word on. " + opened.describe.capitalize()
                    + ". Say 'hey VYRON', then your command."
                )
            self._wake_changed(
                "Wake word on. Say 'hey VYRON', then your command."
            )

        threading.Thread(
            target=run, name="vyron-wake-start", daemon=True
        ).start()

    def _stop_detector(self) -> None:
        if self._wake_detector is not None:
            try:
                self._wake_detector.stop()
            except Exception:
                pass

    def _resume_wake_if_enabled(self) -> None:
        """Back to wake listening after a command, if still enabled."""
        if not self._wake_enabled:
            return
        with self._lock:
            if self._state is not VoiceState.IDLE:
                return
        self._start_detector_async()

    def _on_wake_detected(self) -> None:
        """Detector callback (worker thread): begin a command."""
        now = self._clock()
        # Barge-in (Alpha 0.12): "hey VYRON" while VYRON is still
        # speaking cuts the speech off immediately.
        speaking = getattr(self._tts, "is_speaking", False)
        if speaking:
            self.stop_speaking()
        with self._lock:
            if not self._wake_enabled:
                return
            if self._state is not VoiceState.WAKE_LISTENING:
                return
            if now - self._last_detection < self._wake_cooldown:
                return  # false-trigger / double-fire guard
            self._last_detection = now
            self._wake_initiated = True
            self._pending_wake_recording = True
            self._set_state(VoiceState.RECORDING)
        # Free the microphone for command recording and avoid hearing
        # our own "Yes?" as another wake word.
        self._stop_detector()
        # Immediate earcon + orb already switched to Listening;
        # the spoken ack follows without waiting for anything.
        self._play_ack_sound()
        self.announce(wake_ack(self.effective_language(), self._ack_index))
        self._ack_index += 1
        # Alpha 0.12.1: wait for the spoken ack to FINISH before
        # opening the recorder. 0.12 started recording 0.35s after
        # a ~1.5s ack ("Haan, sun raha hoon."), so VYRON recorded
        # its own voice into every wake command and the transcript
        # came back garbled/refused - voice looked dead while
        # typed commands worked. Bounded wait, never stuck.
        def begin_after_ack() -> None:
            deadline = self._clock() + 3.0
            # Give TTS a moment to actually start.
            time.sleep(self._wake_reply_delay)
            while (
                getattr(self._tts, "is_speaking", False)
                and self._clock() < deadline
            ):
                time.sleep(0.05)
            self._begin_wake_recording()

        threading.Thread(
            target=begin_after_ack, name="vyron-wake-ack", daemon=True
        ).start()

    def _begin_wake_recording(self) -> None:
        with self._lock:
            if not self._pending_wake_recording:
                return
            self._pending_wake_recording = False
            self._pending_timer = None
            if self._state is not VoiceState.RECORDING:
                return
            started = self._start_recording_locked(wake_initiated=True)
        if not started:
            self._resume_wake_if_enabled()

    def _cancel_pending_locked(self) -> None:
        self._pending_wake_recording = False
        self._cancel(self._pending_timer)
        self._pending_timer = None

    # -- recording -------------------------------------------------------------

    def toggle(self) -> bool:
        """Microphone button / F9: start, or stop and transcribe."""
        if self._state is VoiceState.RECORDING:
            return self.stop_recording()
        if self._state in (VoiceState.IDLE, VoiceState.WAKE_LISTENING):
            return self.start_recording()
        return False  # Transcribing; the watchdog guarantees recovery.

    def start_recording(self) -> bool:
        """Push-to-talk recording (also used after a wake word)."""
        with self._lock:
            if self._state not in (
                VoiceState.IDLE,
                VoiceState.WAKE_LISTENING,
            ):
                return False
            was_wake_listening = (
                self._state is VoiceState.WAKE_LISTENING
            )
            self._wake_initiated = False
            self._set_state(VoiceState.RECORDING)
        if was_wake_listening:
            # One microphone, one owner (Alpha 0.12.1): close the
            # wake stream BEFORE opening the recorder. Two streams
            # on the same Windows device can make the recorder
            # open silent or fail, so Speak appeared dead while
            # wake listening was on.
            self._stop_detector()
        with self._lock:
            if self._state is not VoiceState.RECORDING:
                started = False
            else:
                started = self._start_recording_locked(
                    wake_initiated=False
                )
        if not started:
            self._resume_wake_if_enabled()
        return started

    def _start_recording_locked(self, wake_initiated: bool) -> bool:
        """Open the microphone. Caller holds the lock; state RECORDING."""
        if not self._stt_available():
            self._set_state(VoiceState.IDLE)
            self._fail(
                "Voice input needs a free Groq API key (the same "
                "key the Groq brain uses). Add one with "
                "'.venv\\Scripts\\python.exe -m vyron.setup_brain "
                "--groq' and restart VYRON. Typed commands still "
                "work."
            )
            return False
        try:
            self._recorder.start()
        except RecordingError as exc:
            self._set_state(VoiceState.IDLE)
            self._fail(str(exc))
            return False
        except Exception:
            self._set_state(VoiceState.IDLE)
            self._fail(
                "I could not open the microphone. Typed commands "
                "still work."
            )
            return False
        opened = getattr(self._recorder, "open_result", None)
        if opened is not None and opened.sample_rate != 16000:
            self._notice(
                "Listening. " + opened.describe.capitalize() + "."
            )
        try:
            self._timer = self._make_timer(
                self._max_seconds, self._auto_stop
            )
        except Exception:
            # Without the auto-stop timer the microphone could be
            # left open: stop and fail honestly.
            self._timer = None
            try:
                self._recorder.stop()
            except Exception:
                pass
            self._set_state(VoiceState.IDLE)
            self._fail(
                "I could not start voice recording safely. Typed "
                "commands still work."
            )
            return False
        self._start_silence_monitor(wake_initiated)
        return True

    def _auto_stop(self) -> None:
        self.stop_recording()

    # -- silence / no-speech auto-stop ------------------------------------------

    def _start_silence_monitor(self, wake_initiated: bool) -> None:
        recent_rms = getattr(self._recorder, "recent_rms", None)
        if not callable(recent_rms):
            return  # Recorder cannot report levels; manual/max stop.
        self._silence_stop.clear()
        if self._followup_recording:
            no_speech_limit = self._followup_seconds
        elif wake_initiated:
            no_speech_limit = self._wake_no_speech
        else:
            no_speech_limit = self._push_no_speech

        def monitor() -> None:
            started = self._clock()
            last_speech: Optional[float] = None
            calibration: list[float] = []
            threshold = _SPEECH_RMS
            self.noise_floor = 0.0
            self.speech_threshold = threshold
            while not self._silence_stop.wait(0.1):
                if self._state is not VoiceState.RECORDING:
                    return
                try:
                    level = float(recent_rms())
                except Exception:
                    return
                now = self._clock()
                elapsed = now - started
                if elapsed <= _CALIBRATION_SECONDS:
                    # Measure the room first. The quietest sample
                    # approximates the noise floor even if the user
                    # starts speaking immediately; loud speech
                    # during calibration still counts as speech.
                    calibration.append(level)
                    floor = min(calibration)
                    self.noise_floor = floor
                    threshold = adaptive_speech_threshold(floor)
                    self.speech_threshold = threshold
                    if level >= _SPEECH_RMS:
                        last_speech = now
                    continue
                if level >= threshold:
                    last_speech = now
                elif last_speech is not None:
                    if now - last_speech >= self._silence_seconds:
                        self.stop_recording()
                        return
                elif elapsed >= no_speech_limit:
                    self._cancel_recording_no_speech(wake_initiated)
                    return

        threading.Thread(
            target=monitor, name="vyron-silence", daemon=True
        ).start()

    def _cancel_recording_no_speech(self, wake_initiated: bool) -> None:
        with self._lock:
            if self._state is not VoiceState.RECORDING:
                return
            self._generation += 1
            self._cancel(self._timer)
            self._timer = None
            self._silence_stop.set()
            self._set_state(VoiceState.IDLE)
        try:
            self._recorder.stop()  # discard; nothing is transcribed
        except Exception:
            pass
        if self._followup_recording:
            self._followup_recording = False
            # Quiet: the follow-up window simply expired.
        elif wake_initiated:
            self._notice(
                "I heard the wake word but no command followed, so "
                "I went back to listening. Say 'hey VYRON' and then "
                "your command."
            )
        else:
            self._fail(
                "I did not hear anything, so I stopped listening. "
                "Watch the microphone level bar while speaking: "
                "if it stays flat, check the Windows default "
                "input device and microphone privacy settings, "
                "or run '.venv\\Scripts\\python.exe -m "
                "vyron.voice_check'. Press Speak and try again, "
                "or type the command."
            )
        self._resume_wake_if_enabled()

    # -- stop + transcribe ---------------------------------------------------------

    def stop_recording(self) -> bool:
        with self._lock:
            if self._state is not VoiceState.RECORDING:
                return False
            if self._pending_wake_recording:
                # Stopped during the "Yes?" pause: nothing recorded.
                self._cancel_pending_locked()
                self._generation += 1
                self._set_state(VoiceState.IDLE)
                resume = True
            else:
                resume = False
                self._cancel(self._timer)
                self._timer = None
                self._silence_stop.set()
                self._generation += 1
                generation = self._generation
                self._set_state(VoiceState.TRANSCRIBING)
                # Watchdog: whatever hangs below, the UI returns to
                # Ready within transcribe_timeout.
                try:
                    self._watchdog = self._make_timer(
                        self._transcribe_timeout,
                        lambda: self._transcribe_watchdog(generation),
                    )
                except Exception:
                    self._watchdog = None
                worker = threading.Thread(
                    target=self._transcribe_worker,
                    args=(generation,),
                    daemon=True,
                )
                self._worker = worker
                worker.start()
        if resume:
            self._resume_wake_if_enabled()
        return True

    def _transcribe_watchdog(self, generation: int) -> None:
        with self._lock:
            if generation != self._generation:
                return
            if self._state is not VoiceState.TRANSCRIBING:
                return
            self._generation += 1  # discard the late result
            self._watchdog = None
            self._set_state(VoiceState.IDLE)
        self._fail(
            "Transcription took too long, so I stopped waiting and "
            "returned to Ready. Check your internet connection and "
            "try again, or type the command."
        )
        self._resume_wake_if_enabled()

    def _transcribe_worker(self, generation: int) -> None:
        transcript: Optional[str] = None
        error: Optional[str] = None
        try:
            audio_wav = self._recorder.stop()
            if len(audio_wav) <= _MIN_WAV_BYTES:
                error = (
                    "I did not hear anything. Press Speak, say your "
                    "command, and pause - it stops by itself. Or "
                    "type the command."
                )
            else:
                transcript = self._stt.transcribe(audio_wav)
        except SttError as exc:
            error = exc.user_message
        except RecordingError as exc:
            error = str(exc)
        except Exception:
            error = (
                "Voice input failed unexpectedly. Typed commands "
                "still work."
            )
        with self._lock:
            if generation != self._generation:
                return  # watchdog already recovered; discard stale
            self._cancel(self._watchdog)
            self._watchdog = None
            self._set_state(VoiceState.IDLE)
        self._followup_recording = False
        if error:
            self._fail(error)
        elif transcript and looks_garbled(transcript):
            # Alpha 0.13.1: never answer a garbled transcript
            # confidently - show it and ask for a repeat.
            self._fail(
                f'I heard "{transcript}" but it was not clear. '
                "Please say it again a little closer to the "
                "microphone, or type it."
            )
        elif transcript:
            self.last_language = detect_language(transcript)
            # Barge-in by voice: "stop" / "ruko" cuts speech and
            # is not submitted as a command.
            words = {
                w.strip(".,!?").lower()
                for w in transcript.split()
            }
            if words and words <= {
                "stop", "ruko", "ruk", "bas", "chup", "vyron",
                "hey",
            }:
                self.stop_speaking()
                self._notice("Stopped.")
            else:
                try:
                    self.on_transcript(transcript)
                except Exception:
                    pass
        self._resume_wake_if_enabled()

    def wait_idle(self, timeout: float = 5.0) -> bool:
        """Block until idle/wake-listening (tests and shutdown)."""
        worker = self._worker
        if worker is not None:
            worker.join(timeout)
        return self._state in (VoiceState.IDLE, VoiceState.WAKE_LISTENING)

    # -- spoken replies ------------------------------------------------------------

    def announce(self, text: str, followup: bool = False) -> bool:
        """Speak a short reply summary unless muted/unavailable.

        Runs on a worker thread: spawning the speech process can
        take a moment and must never block the UI thread.
        """
        if self.muted or self._tts is None or not text.strip():
            return False
        tts = self._tts

        def speak() -> None:
            # Alpha 0.12.1: the lock covers only starting speech.
            # Holding it while waiting for speech to finish queued
            # the wake acknowledgement behind a long reply, so
            # "hey VYRON" appeared to get no response at all.
            with self._announce_lock:
                try:
                    tts.speak(text)
                except Exception:
                    pass
            if followup:
                deadline = self._clock() + 20.0
                while (
                    getattr(tts, "is_speaking", False)
                    and self._clock() < deadline
                ):
                    time.sleep(0.1)
                # Only open the mic if nothing else claimed it
                # meanwhile (wake detection, Speak, typed command
                # turning wake off, shutdown).
                if self._wake_enabled and self._state in (
                    VoiceState.IDLE, VoiceState.WAKE_LISTENING
                ):
                    self.begin_followup()

        worker = threading.Thread(
            target=speak, name="vyron-announce", daemon=True
        )
        self._announce_worker = worker
        worker.start()
        return True

    def wait_announce(self, timeout: float = 5.0) -> bool:
        worker = self._announce_worker
        if worker is not None:
            worker.join(timeout)
            return not worker.is_alive()
        return True

    def _play_ack_sound(self) -> None:
        if self.muted:
            return
        try:
            if self._ack_sound is not None:
                self._ack_sound()
                return
            import sys
            if sys.platform == "win32":
                # Beep is synchronous; never block the detector
                # worker thread that must free the microphone.
                def beep() -> None:
                    try:
                        import winsound
                        winsound.Beep(880, 90)
                    except Exception:
                        pass
                threading.Thread(target=beep, daemon=True).start()
        except Exception:
            pass

    def begin_followup(self) -> bool:
        """Listen briefly for a follow-up, no wake word needed.

        Alpha 0.12: after a spoken reply, a 5-second window lets
        the user just continue ("aur battery bhi batao"). Silence
        quietly returns to wake listening.
        """
        if not self._wake_enabled:
            return False
        with self._lock:
            if self._state not in (
                VoiceState.IDLE, VoiceState.WAKE_LISTENING
            ):
                return False
            self._followup_recording = True
            self._wake_initiated = True
            self._set_state(VoiceState.RECORDING)
        # Close wake stream before opening recorder (see
        # start_recording): never two owners of one microphone.
        self._stop_detector()
        with self._lock:
            if self._state is not VoiceState.RECORDING:
                started = False
            else:
                started = self._start_recording_locked(
                    wake_initiated=True
                )
        if not started:
            self._followup_recording = False
            self._resume_wake_if_enabled()
        return started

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

    # -- settings (Alpha 0.14) -------------------------------------------

    def effective_language(self) -> str:
        """Configured voice language, or the last detected one."""
        if self.voice_language in ("hi", "en"):
            return self.voice_language
        return self.last_language

    def set_voice_language(self, language: str) -> None:
        if language not in ("auto", "hi", "en"):
            return
        self.voice_language = language
        for target in (self._tts, self._stt):
            setter = getattr(target, "set_preferred_language", None)
            if callable(setter):
                try:
                    setter(language)
                except Exception:
                    pass

    def set_tts_engine(self, engine: str) -> None:
        """Switch speech engine live; unknown/fake TTS is left alone."""
        if engine not in ("edge", "sapi") or engine == self.tts_engine:
            if engine in ("edge", "sapi"):
                self.tts_engine = engine
            return
        self.stop_speaking()
        if engine == "sapi":
            self._tts = WindowsSpeechTTS()
        else:
            from vyron.voice.neural_tts import NeuralTTS
            cache = None
            try:
                from vyron.config.settings import Settings
                cache = Settings.from_env().data_dir / "tts-cache"
            except Exception:
                pass
            self._tts = NeuralTTS(cache_dir=cache)
        self.tts_engine = engine
        self.set_voice_language(self.voice_language)

    def shutdown(self) -> None:
        self._wake_enabled = False
        self._stop_detector()
        self._cancel(self._timer)
        self._cancel(self._watchdog)
        self._cancel(self._pending_timer)
        self._timer = self._watchdog = self._pending_timer = None
        self._silence_stop.set()
        with self._lock:
            self._generation += 1
            self._pending_wake_recording = False
            if self._state is VoiceState.RECORDING:
                try:
                    self._recorder.stop()
                except Exception:
                    pass
            if self._state is not VoiceState.IDLE:
                self._set_state(VoiceState.IDLE)
        self.stop_speaking()


def _build_tts(settings):
    """Neural Edge voices by default, SAPI fallback/offline option."""
    if getattr(settings, "tts_engine", "edge") == "sapi":
        return WindowsSpeechTTS()
    from vyron.voice.neural_tts import NeuralTTS

    return NeuralTTS(cache_dir=settings.data_dir / "tts-cache")


def build_default_voice_controller(settings=None) -> VoiceController:
    """Real wiring: sounddevice mic, Groq Whisper, Windows voices,
    and the local sherpa-onnx wake-word detector (off until the user
    enables it, unless VYRON_WAKE_WORD=1 was set deliberately).

    The Groq key comes from the existing environment/.env secret
    loader; with no key the controller still builds and reports the
    missing key honestly when voice is used.
    """
    from vyron.config.secrets import get_secret
    from vyron.config.settings import Settings
    from vyron.voice.wake_word import SherpaWakeWordDetector

    settings = settings or Settings.from_env()
    detector = SherpaWakeWordDetector(settings.data_dir)
    controller = VoiceController(
        recorder=SoundDeviceRecorder(data_dir=settings.data_dir),
        stt=GroqWhisperSTT(
            get_secret("GROQ_API_KEY"), model=settings.stt_model
        ),
        tts=_build_tts(settings),
        max_seconds=settings.voice_max_seconds,
        muted=not settings.tts_enabled,
        wake_detector=detector,
        silence_seconds=settings.voice_silence_seconds,
    )
    detector.on_status = controller._notice
    if settings.wake_word_enabled:
        controller.set_wake_enabled(True)
    return controller
