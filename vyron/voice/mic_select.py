"""Find a microphone that actually hears (Alpha 0.11.2).

Laptop evidence: every package present, microphone opened, yet peak
RMS 0.0001 - the Windows default endpoint (a 4-channel Intel
microphone array) delivered silence on the channel VYRON read,
while other endpoints (WASAPI variants, Realtek mic input) were
never tried. This module probes each real input device, measures
every channel separately, ranks them, and persists the loudest
device + channel so the app stops guessing.
"""

from __future__ import annotations

import array
import json
import math
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Optional

CHOICE_FILENAME = "mic-choice.json"
# Loopback / alias endpoints that never hear the user's voice.
_EXCLUDED_MARKERS = (
    "stereo mix",
    "pc speaker",
    "loopback",
    "sound mapper",
    "primary sound capture",
    "what u hear",
)
MIN_USABLE_RMS = 0.002


@dataclass
class MicChoice:
    device_index: int
    device_name: str
    channel: int
    peak_rms: float

    def describe(self) -> str:
        return (
            f"{self.device_name} (device {self.device_index}, "
            f"channel {self.channel}, peak RMS {self.peak_rms:.4f})"
        )


@dataclass
class ProbeResult:
    device_index: int
    device_name: str
    channel_peaks: list[float]
    error: Optional[str] = None

    @property
    def best_channel(self) -> int:
        if not self.channel_peaks:
            return 0
        return max(
            range(len(self.channel_peaks)),
            key=lambda i: self.channel_peaks[i],
        )

    @property
    def peak_rms(self) -> float:
        return max(self.channel_peaks, default=0.0)

    def to_choice(self) -> MicChoice:
        return MicChoice(
            device_index=self.device_index,
            device_name=self.device_name,
            channel=self.best_channel,
            peak_rms=self.peak_rms,
        )


def is_loopback_name(name: str) -> bool:
    lowered = str(name).lower()
    return any(marker in lowered for marker in _EXCLUDED_MARKERS)


def candidate_devices(sd) -> list[dict]:
    """Real input devices, loopbacks/aliases and duplicates removed."""
    try:
        devices = list(sd.query_devices())
    except Exception:
        return []
    seen: set[tuple] = set()
    candidates: list[dict] = []
    for index, device in enumerate(devices):
        try:
            channels = int(device.get("max_input_channels", 0) or 0)
        except Exception:
            channels = 0
        if channels < 1:
            continue
        name = str(device.get("name", "unknown microphone"))
        if is_loopback_name(name):
            continue
        try:
            rate = int(round(float(device.get("default_samplerate", 0))))
        except Exception:
            rate = 0
        key = (name.lower(), channels, rate)
        if key in seen:
            continue
        seen.add(key)
        candidates.append(
            {
                "index": index,
                "name": name,
                "channels": channels,
                "default_rate": rate,
            }
        )
    return candidates


def channel_rms(pcm: bytes, channels: int) -> list[float]:
    """Per-channel RMS (0..1) of interleaved 16-bit PCM."""
    channels = max(1, int(channels))
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    peaks = []
    for channel in range(channels):
        values = samples[channel::channels]
        if not values:
            peaks.append(0.0)
        else:
            peaks.append(
                math.sqrt(sum(v * v for v in values) / len(values))
                / 32768.0
            )
    return peaks


def _probe_one(sd, device: dict, seconds: float, sleep) -> ProbeResult:
    channels = min(4, max(1, int(device["channels"])))
    rates = []
    for rate in (device.get("default_rate") or 0, 16000, 44100, 48000):
        if rate and rate not in rates:
            rates.append(int(rate))
    peaks = [0.0] * channels
    last_error: Optional[str] = None
    for rate in rates:
        def callback(indata, frames, time_info, status):
            try:
                levels = channel_rms(bytes(indata), channels)
            except Exception:
                return
            for i, level in enumerate(levels):
                if level > peaks[i]:
                    peaks[i] = level

        stream = None
        try:
            stream = sd.RawInputStream(
                samplerate=rate,
                channels=channels,
                dtype="int16",
                blocksize=max(1, int(rate * 0.1)),
                callback=callback,
                device=device["index"],
            )
            stream.start()
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"[:140]
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
            continue
        try:
            sleep(seconds)
        finally:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
        return ProbeResult(
            device_index=device["index"],
            device_name=device["name"],
            channel_peaks=peaks,
        )
    return ProbeResult(
        device_index=device["index"],
        device_name=device["name"],
        channel_peaks=[],
        error=last_error or "could not open",
    )


def probe_devices(
    sd,
    seconds_each: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
    emit: Optional[Callable[[str], None]] = None,
) -> list[ProbeResult]:
    """Probe every candidate while the user keeps speaking.

    Results are ranked loudest first. The user should speak
    continuously for the whole probe; each device gets
    ``seconds_each`` seconds.
    """
    candidates = candidate_devices(sd)
    results: list[ProbeResult] = []
    for position, device in enumerate(candidates, start=1):
        if emit is not None:
            emit(
                f"Probing microphone {position}/{len(candidates)}: "
                f"{device['name']} - keep speaking..."
            )
        results.append(_probe_one(sd, device, seconds_each, sleep))
    results.sort(key=lambda result: result.peak_rms, reverse=True)
    return results


def best_choice(results: list[ProbeResult]) -> Optional[MicChoice]:
    for result in results:
        if result.peak_rms >= MIN_USABLE_RMS:
            return result.to_choice()
    return None


def save_choice(data_dir: Path, choice: MicChoice) -> Path:
    path = Path(data_dir) / CHOICE_FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(choice), indent=2), encoding="utf-8")
    return path


def load_choice(data_dir: Optional[Path]) -> Optional[MicChoice]:
    if data_dir is None:
        return None
    try:
        raw = json.loads(
            (Path(data_dir) / CHOICE_FILENAME).read_text(encoding="utf-8")
        )
        return MicChoice(
            device_index=int(raw["device_index"]),
            device_name=str(raw["device_name"]),
            channel=max(0, int(raw["channel"])),
            peak_rms=float(raw.get("peak_rms", 0.0)),
        )
    except Exception:
        return None


def resolve_choice(sd, choice: Optional[MicChoice]) -> Optional[MicChoice]:
    """Re-resolve a saved choice against current device indices.

    Device indices shift when hardware changes, so match by name
    first and only fall back to the saved index when it still
    points at a real input device.
    """
    if choice is None:
        return None
    candidates = candidate_devices(sd)
    for device in candidates:
        if device["name"].lower() == choice.device_name.lower():
            return MicChoice(
                device_index=device["index"],
                device_name=device["name"],
                channel=min(choice.channel, device["channels"] - 1),
                peak_rms=choice.peak_rms,
            )
    for device in candidates:
        if device["index"] == choice.device_index:
            return MicChoice(
                device_index=device["index"],
                device_name=device["name"],
                channel=min(choice.channel, device["channels"] - 1),
                peak_rms=choice.peak_rms,
            )
    return None
