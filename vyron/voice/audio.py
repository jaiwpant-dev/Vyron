"""Shared microphone opening with sample-rate fallback (Alpha 0.11.2).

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


def normalize_pcm(pcm: bytes, target_rms: float = 0.08,
                  max_gain: float = 20.0) -> bytes:
    """Boost a quiet-but-nonzero recording toward ``target_rms``.

    Silence stays silence; loud audio is untouched; gain is capped
    and samples are clipped safely. Helps Whisper/wake detection
    when the microphone level is low but real.
    """
    level = pcm_rms(pcm)
    if level < 0.0005 or level >= target_rms:
        return pcm
    gain = min(max_gain, target_rms / level)
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    boosted = array.array(
        "h",
        [max(-32768, min(32767, int(round(v * gain))))
         for v in samples],
    )
    return boosted.tobytes()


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
        channel: Optional[int] = None,
    ) -> None:
        self.source_rate = int(source_rate)
        self.channels = max(1, int(channels))
        # Fixed channel (from mic probe) or None: stereo downmix,
        # >2ch loudest channel per chunk (mic arrays often carry
        # speech on one channel and silence on channel 0).
        self.channel = channel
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
            usable = len(samples) - (len(samples) % self.channels)
            frames = usable // self.channels
            if self.channel is not None:
                pick = min(self.channel, self.channels - 1)
                self._buffer.extend(
                    samples[pick:usable:self.channels]
                )
            elif self.channels > 2:
                # Loudest channel wins; averaging a 4-channel array
                # with three silent channels buries the voice.
                energies = [
                    sum(
                        v * v
                        for v in samples[ch:usable:self.channels]
                    )
                    for ch in range(self.channels)
                ]
                pick = max(range(self.channels),
                           key=lambda ch: energies[ch])
                self._buffer.extend(
                    samples[pick:usable:self.channels]
                )
            else:
                mono = []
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
    device_index: Optional[int] = None
    device_name: Optional[str] = None
    channel: Optional[int] = None

    @property
    def describe(self) -> str:
        where = (
            f" on {self.device_name}" if self.device_name else ""
        )
        if self.sample_rate == TARGET_SAMPLE_RATE and self.channels == 1:
            return f"microphone open at 16000 Hz mono{where}"
        return (
            f"microphone open at {self.sample_rate} Hz, "
            f"{self.channels} channel(s), resampled to 16000 Hz "
            f"mono{where}"
        )


class MicOpenError(Exception):
    """Every microphone configuration failed. Message is user-safe."""

    def __init__(self, attempts: list[str]) -> None:
        self.attempts = attempts
        detail = "; ".join(attempts) if attempts else "no device"
        super().__init__(detail)


def _device_info(sd, device_index):
    try:
        if device_index is None:
            return sd.query_devices(kind="input")
        return sd.query_devices(device_index)
    except Exception:
        return None


def _candidate_configs(sd, device_index=None) -> list[tuple[int, int]]:
    """Ordered (sample_rate, channels) configurations to try."""
    device = _device_info(sd, device_index)
    default_rate = 0
    max_channels = 1
    if device:
        try:
            default_rate = int(round(float(device["default_samplerate"])))
        except Exception:
            default_rate = 0
        try:
            max_channels = int(device.get("max_input_channels", 1))
        except Exception:
            max_channels = 1
    configs: list[tuple[int, int]] = []
    if max_channels > 2:
        # Mic arrays: mono reads channel 0, which may be silent.
        # Open all channels and take the loudest / probed one.
        multi = min(4, max_channels)
        configs.append((TARGET_SAMPLE_RATE, multi))
        if default_rate:
            configs.append((default_rate, multi))
    configs.append((TARGET_SAMPLE_RATE, 1))
    if default_rate:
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
    device_index: Optional[int] = None,
    device_name: Optional[str] = None,
    channel: Optional[int] = None,
) -> MicOpenResult:
    """Open and start an input stream delivering 16 kHz mono PCM.

    ``callback`` receives ``(pcm_bytes, frames, time_info, status)``
    exactly like a sounddevice raw callback, except the bytes are
    always converted to ``target_rate`` mono first. Raises
    :class:`MicOpenError` listing what was tried when every
    configuration is rejected.
    """
    attempts: list[str] = []
    for rate, channels in _candidate_configs(sd, device_index):
        resampler = PcmResampler(rate, channels, target_rate,
                                 channel=channel)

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
            stream_kwargs = {}
            if device_index is not None:
                stream_kwargs["device"] = device_index
            stream = sd.RawInputStream(
                samplerate=rate,
                channels=channels,
                dtype="int16",
                blocksize=max(1, int(rate * blocksize_ms / 1000)),
                callback=raw_callback,
                **stream_kwargs,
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
            device_index=device_index,
            device_name=device_name,
            channel=channel,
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
