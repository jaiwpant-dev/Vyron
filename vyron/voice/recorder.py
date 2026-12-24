"""Microphone recording for push-to-talk voice input.

Alpha 0.11.2 mic-selection: the microphone is opened through the shared
fallback helper in :mod:`vyron.voice.audio` - 16 kHz mono first,
then the device's native rate (44.1/48 kHz on most Windows WASAPI
devices, which often reject 16 kHz outright) resampled to 16 kHz
mono. Recordings are therefore always 16 kHz mono WAV bytes in
memory, whatever the hardware accepted, and an open failure says
exactly which configurations were tried.

The import is lazy and every failure raises :class:`RecordingError`
with a plain-language message. Audio lives only in memory.
"""

from __future__ import annotations

import io
import threading
import wave
from typing import Optional, Protocol

from vyron.voice.audio import (
    MicOpenError,
    MicOpenResult,
    default_input_description,
    normalize_pcm,
    open_microphone,
    pcm_rms,
)

SAMPLE_RATE = 16000  # Whisper's native rate; mono 16-bit PCM.

_INSTALL_FIX = (
    "Microphone support is not installed in VYRON's Python "
    "environment (installing into a different Python does not "
    "count). Fix: run '.venv\\Scripts\\python.exe -m pip install "
    "-r requirements.txt' in the VYRON folder, then restart VYRON."
)
_DIAGNOSTIC_HINT = (
    "Run '.venv\\Scripts\\python.exe -m vyron.voice_check' in the "
    "VYRON folder and share its output for a full diagnosis."
)


class RecordingError(Exception):
    """Recording could not start or finish. Message is user-safe."""


def pcm_to_wav(pcm: bytes, sample_rate: int = SAMPLE_RATE) -> bytes:
    """Wrap raw mono 16-bit PCM in a WAV container (in memory)."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)
    return buffer.getvalue()


class Recorder(Protocol):
    """Push-to-talk recorder seam (fakes implement this in tests)."""

    @property
    def is_recording(self) -> bool: ...

    def start(self) -> None:
        """Begin capturing. Raise RecordingError if unavailable."""
        ...

    def stop(self) -> bytes:
        """Stop capturing and return WAV bytes (possibly near-empty)."""
        ...


class SoundDeviceRecorder:
    """Default recorder backed by sounddevice/PortAudio.

    ``sounddevice_module`` is a test seam; production leaves it None
    and the real package is imported lazily.
    """

    def __init__(
        self,
        sample_rate: int = SAMPLE_RATE,
        sounddevice_module=None,
        data_dir=None,
        mic_choice=None,
    ) -> None:
        self._sample_rate = sample_rate
        self._sd_module = sounddevice_module
        self._data_dir = data_dir
        self._mic_choice = mic_choice
        self._stream = None
        self._chunks: list[bytes] = []
        self._lock = threading.Lock()
        self.open_result: Optional[MicOpenResult] = None
        self._peak_rms = 0.0
        self._last_rms = 0.0

    @property
    def is_recording(self) -> bool:
        return self._stream is not None

    @property
    def peak_rms(self) -> float:
        """Loudest RMS level seen since recording started."""
        return self._peak_rms

    def recent_rms(self, seconds: float = 0.3) -> float:
        """RMS level (0..1) of the most recent audio; 0 if none.

        Used by silence detection and the UI level meter. Chunks
        are always 16 kHz mono (see the audio helper).
        """
        want = max(2, int(self._sample_rate * seconds) * 2)
        with self._lock:
            tail = b"".join(self._chunks)[-want:]
        if not tail:
            return self._last_rms if self.is_recording else 0.0
        return pcm_rms(tail)

    @property
    def recorded_seconds(self) -> float:
        with self._lock:
            total = sum(len(chunk) for chunk in self._chunks)
        return total / (self._sample_rate * 2)  # mono 16-bit

    def _callback(self, indata, frames, time_info, status) -> None:
        # Audio helper already converted to 16 kHz mono. Copy bytes,
        # never block, never raise into the audio callback.
        try:
            chunk = bytes(indata)
        except Exception:
            return
        level = pcm_rms(chunk)
        self._last_rms = level
        if level > self._peak_rms:
            self._peak_rms = level
        with self._lock:
            self._chunks.append(chunk)

    def _sounddevice(self):
        if self._sd_module is not None:
            return self._sd_module
        import sounddevice

        return sounddevice

    def availability(self) -> tuple[bool, str]:
        """(ready, plain reason) without opening the microphone."""
        try:
            sd = self._sounddevice()
        except Exception:
            return False, _INSTALL_FIX
        description = default_input_description(sd)
        if description is None:
            return False, (
                "No microphone was found. Connect one and allow "
                "desktop apps to use it (Settings > Privacy & "
                "security > Microphone). " + _DIAGNOSTIC_HINT
            )
        return True, f"Microphone ready: {description}."

    def start(self) -> None:
        if self._stream is not None:
            return
        try:
            sd = self._sounddevice()
        except Exception:
            raise RecordingError(
                _INSTALL_FIX + " Typed commands still work."
            ) from None
        with self._lock:
            self._chunks = []
        self._peak_rms = 0.0
        self._last_rms = 0.0
        self.open_result = None
        choice = self._mic_choice
        if choice is None and self._data_dir is not None:
            from vyron.voice.mic_select import load_choice, resolve_choice

            choice = resolve_choice(sd, load_choice(self._data_dir))
        try:
            result = open_microphone(
                sd,
                self._callback,
                target_rate=self._sample_rate,
                device_index=choice.device_index if choice else None,
                device_name=choice.device_name if choice else None,
                channel=choice.channel if choice else None,
            )
        except MicOpenError as exc:
            raise RecordingError(
                "I could not open the microphone at any sample "
                f"rate ({exc}). Check that a microphone is "
                "connected, set as the Windows default input "
                "device, and that Windows allows desktop apps to "
                "use it (Settings > Privacy & security > "
                "Microphone). " + _DIAGNOSTIC_HINT
                + " Typed commands still work."
            ) from None
        except Exception:
            raise RecordingError(
                "I could not open the microphone. Check that a "
                "microphone is connected and that Windows allows "
                "desktop apps to use it (Settings > Privacy & "
                "security > Microphone). " + _DIAGNOSTIC_HINT
                + " Typed commands still work."
            ) from None
        self.open_result = result
        self._stream = result.stream  # already started by helper

    def stop(self) -> bytes:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass  # Keep whatever audio was captured.
        with self._lock:
            pcm = b"".join(self._chunks)
            self._chunks = []
        # Quiet-but-real speech gets a capped gain boost so
        # transcription can hear it; silence stays silence.
        return pcm_to_wav(normalize_pcm(pcm), self._sample_rate)
