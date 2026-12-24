"""Shared microphone opening with sample-rate fallback (Alpha 0.11.1).

Root cause this fixes: VYRON opened the microphone at a fixed
16 kHz mono. Many Windows WASAPI devices only accept their native
rate (44.1/48 kHz) and reject 16 kHz outright, or open and deliver
silence, so voice looked alive (spinning orb) while hearing
nothing. Both push-to-talk recording and wake-word listening now
share this helper:

1. Try 16 kHz mono first (no conversion needed when it works).
2. Then the device's own default sample rate (mono, then stereo),
   resampling to 16 kHz mono in the callback.
3. Then common rates (44.1/48 kHz, mono and stereo).

Whatever the device accepts, callers always receive 16 kHz mono
16-bit PCM chunks, so WAV output and the wake-word spotter never
change. Every attempt that fails is remembered so the final error
can say exactly what was tried instead of a bare "could not open".
"""

from __future__ import annotations

import array
import math
from dataclasses import dataclass, field
from typing import Callable, Optional

TARGET_SAMPLE_RATE = 16000


def pcm_rms(pcm: bytes) -> float:
    """RMS level (0..1) of mono 16-bit PCM bytes; 0 for empty."""
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    if not samples:
        return 0.0
    return math.sqrt(
        sum(v * v for v in samples) / len(samples)
    ) / 32768.0


class PcmResampler:
    """Stateful linear-interpolation resampler to 16 kHz mono.

    Input is interleaved 16-bit PCM at ``source_rate`` with
    ``channels`` channels; output is mono 16-bit PCM at
    ``target_rate``. State (fractional position + tail samples) is
    kept across chunks so chunk boundaries do not click or drift.
    Linear interpolation is more than adequate for speech
    recognition and keyword spotting.
    """

    def __init__(
        self,
        source_rate: int,
        channels: int = 1,
        target_rate: int = TARGET_SAMPLE_RATE,
    ) -> None:
        self.source_rate = int(source_rate)
        self.channels = max(1, int(channels))
        self.target_rate = int(target_rate)
        self._buffer: list[int] = []
        self._pos = 0.0

    @property
    def passthrough(self) -> bool:
        return (
            self.source_rate == self.target_rate and self.channels == 1
        )

    def process(self, pcm: bytes) -> bytes:
        """Convert one raw chunk to 16 kHz mono PCM bytes."""
        if self.passthrough:
            return pcm[: len(pcm) - (len(pcm) % 2)]
        samples = array.array("h")
        samples.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
        if self.channels > 1:
            mono = []
            usable = len(samples) - (len(samples) % self.channels)
            for index in range(0, usable, self.channels):
                total = sum(
                    samples[index + offset]
                    for offset in range(self.channels)
                )
                mono.append(total // self.channels)
            self._buffer.extend(mono)
        else:
            self._buffer.extend(samples)
        if self.source_rate == self.target_rate:
            out = array.array("h", self._buffer)
            self._buffer = []
            return out.tobytes()
        step = self.source_rate / self.target_rate
        out_values: list[int] = []
        buffer = self._buffer
        pos = self._pos
        while pos + 1.0 < len(buffer):
            index = int(pos)
            fraction = pos - index
            value = buffer[index] * (1.0 - fraction) + (
                buffer[index + 1] * fraction
            )
            out_values.append(max(-32768, min(32767, int(round(value)))))
            pos += step
        consumed = int(pos)
        if consumed > 0:
            # Keep the sample at the fractional position so the next
            # chunk interpolates from the right place.
            self._buffer = buffer[consumed:]
            self._pos = pos - consumed
        else:
            self._pos = pos
        return array.array("h", out_values).tobytes()


@dataclass
class MicOpenResult:
    """A started input stream plus how it was opened."""

    stream: object
    sample_rate: int          # rate the device actually accepted
    channels: int
    attempts: list[str] = field(default_factory=list)

    @property
    def describe(self) -> str:
        if self.sample_rate == TARGET_SAMPLE_RATE and self.channels == 1:
            return "microphone open at 16000 Hz mono"
        return (
            f"microphone open at {self.sample_rate} Hz, "
            f"{self.channels} channel(s), resampled to 16000 Hz mono"
        )


class MicOpenError(Exception):
    """Every microphone configuration failed. Message is user-safe."""

    def __init__(self, attempts: list[str]) -> None:
        self.attempts = attempts
        detail = "; ".join(attempts) if attempts else "no device"
        super().__init__(detail)


def _candidate_configs(sd) -> list[tuple[int, int]]:
    """Ordered (sample_rate, channels) configurations to try."""
    configs: list[tuple[int, int]] = [(TARGET_SAMPLE_RATE, 1)]
    try:
        device = sd.query_devices(kind="input")
    except Exception:
        device = None
    if device:
        try:
            default_rate = int(round(float(device["default_samplerate"])))
        except Exception:
            default_rate = 0
        try:
            max_channels = int(device.get("max_input_channels", 1))
        except Exception:
            max_channels = 1
        if default_rate > 0:
            configs.append((default_rate, 1))
            if max_channels >= 2:
                configs.append((default_rate, 2))
    configs.extend(
        [(48000, 1), (44100, 1), (48000, 2), (44100, 2),
         (TARGET_SAMPLE_RATE, 2)]
    )
    seen: set[tuple[int, int]] = set()
    unique: list[tuple[int, int]] = []
    for config in configs:
        if config not in seen:
            seen.add(config)
            unique.append(config)
    return unique


def _short_error(exc: Exception) -> str:
    text = " ".join(str(exc).split())[:120]
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


def open_microphone(
    sd,
    callback: Callable,
    target_rate: int = TARGET_SAMPLE_RATE,
    blocksize_ms: int = 100,
) -> MicOpenResult:
    """Open and start an input stream delivering 16 kHz mono PCM.

    ``callback`` receives ``(pcm_bytes, frames, time_info, status)``
    exactly like a sounddevice raw callback, except the bytes are
    always converted to ``target_rate`` mono first. Raises
    :class:`MicOpenError` listing what was tried when every
    configuration is rejected.
    """
    attempts: list[str] = []
    for rate, channels in _candidate_configs(sd):
        resampler = PcmResampler(rate, channels, target_rate)

        def raw_callback(indata, frames, time_info, status,
                         _resampler=resampler):
            try:
                converted = _resampler.process(bytes(indata))
            except Exception:
                return
            if converted:
                callback(
                    converted, len(converted) // 2, time_info, status
                )

        stream = None
        try:
            stream = sd.RawInputStream(
                samplerate=rate,
                channels=channels,
                dtype="int16",
                blocksize=max(1, int(rate * blocksize_ms / 1000)),
                callback=raw_callback,
            )
            stream.start()
        except Exception as exc:
            attempts.append(
                f"{rate} Hz/{channels}ch rejected ({_short_error(exc)})"
            )
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
            continue
        return MicOpenResult(
            stream=stream,
            sample_rate=rate,
            channels=channels,
            attempts=attempts,
        )
    raise MicOpenError(attempts)


def default_input_description(sd) -> Optional[str]:
    """'name (48000 Hz, 2 ch)' for the default mic, or None."""
    try:
        device = sd.query_devices(kind="input")
    except Exception:
        return None
    if not device:
        return None
    try:
        if int(device.get("max_input_channels", 0)) < 1:
            return None
    except Exception:
        return None
    name = str(device.get("name", "unknown microphone"))
    try:
        rate = int(round(float(device.get("default_samplerate", 0))))
    except Exception:
        rate = 0
    channels = device.get("max_input_channels", "?")
    if rate:
        return f"{name} ({rate} Hz default, {channels} channel(s))"
    return name
