"""Microphone recording for push-to-talk voice input (Alpha 0.8).

Recording uses ``sounddevice`` (PortAudio) in raw mode: 16 kHz mono
16-bit PCM collected in memory and wrapped as WAV bytes. Raw mode
means no NumPy dependency, and the Windows wheel bundles PortAudio,
so ``pip install -r requirements.txt`` is the only setup step.

The import is lazy and every failure raises :class:`RecordingError`
with a plain-language message: a missing package, a missing
microphone, or a Windows privacy block must never crash VYRON, and
typed commands keep working regardless. Audio lives only in memory;
nothing is written to disk.
"""

from __future__ import annotations

import array
import io
import math
import threading
import wave
from typing import Optional, Protocol

SAMPLE_RATE = 16000  # Whisper's native rate; mono 16-bit PCM.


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
    """Default recorder backed by sounddevice/PortAudio."""

    def __init__(self, sample_rate: int = SAMPLE_RATE) -> None:
        self._sample_rate = sample_rate
        self._stream = None
        self._chunks: list[bytes] = []
        self._lock = threading.Lock()

    @property
    def is_recording(self) -> bool:
        return self._stream is not None

    def recent_rms(self, seconds: float = 0.3) -> float:
        """RMS level (0..1) of the most recent audio; 0 if none.

        Used by the controller's silence detection so a spoken
        command ends by itself instead of waiting for a second
        button press (or the 30-second cap).
        """
        want = max(2, int(self._sample_rate * seconds) * 2)
        with self._lock:
            tail = b"".join(self._chunks)[-want:]
        samples = array.array("h")
        samples.frombytes(tail[: len(tail) - (len(tail) % 2)])
        if not samples:
            return 0.0
        return math.sqrt(
            sum(v * v for v in samples) / len(samples)
        ) / 32768.0

    @property
    def recorded_seconds(self) -> float:
        with self._lock:
            total = sum(len(chunk) for chunk in self._chunks)
        return total / (self._sample_rate * 2)  # mono 16-bit

    def _callback(self, indata, frames, time_info, status) -> None:
        # Runs on PortAudio's thread: copy bytes, never block, and
        # never let an exception escape into the audio callback.
        try:
            chunk = bytes(indata)
        except Exception:
            return
        with self._lock:
            self._chunks.append(chunk)

    def availability(self) -> tuple[bool, str]:
        """(ready, plain reason) without opening the microphone."""
        try:
            import sounddevice
        except Exception:
            return False, (
                "Microphone support is not installed in VYRON's "
                "Python environment. Fix: run "
                "'.venv\\Scripts\\python.exe -m pip install -r "
                "requirements.txt' in the VYRON folder, then restart "
                "VYRON."
            )
        try:
            device = sounddevice.query_devices(kind="input")
            if not device or int(device.get("max_input_channels", 0)) < 1:
                raise ValueError("no input device")
        except Exception:
            return False, (
                "No microphone was found. Connect one and allow "
                "desktop apps to use it (Settings > Privacy & "
                "security > Microphone)."
            )
        return True, "Microphone ready."

    def start(self) -> None:
        if self._stream is not None:
            return
        try:
            import sounddevice
        except Exception:
            raise RecordingError(
                "Microphone support is not installed in VYRON's "
                "Python environment (installing into a different "
                "Python does not count). Fix: run "
                "'.venv\\Scripts\\python.exe -m pip install -r "
                "requirements.txt' in the VYRON folder, then restart "
                "VYRON. Typed commands still work."
            ) from None
        with self._lock:
            self._chunks = []
        try:
            stream = sounddevice.RawInputStream(
                samplerate=self._sample_rate,
                channels=1,
                dtype="int16",
                callback=self._callback,
            )
            stream.start()
        except Exception:
            raise RecordingError(
                "I could not open the microphone. Check that a "
                "microphone is connected and that Windows allows "
                "desktop apps to use it (Settings > Privacy & "
                "security > Microphone). Typed commands still work."
            ) from None
        self._stream = stream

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
        return pcm_to_wav(pcm, self._sample_rate)
