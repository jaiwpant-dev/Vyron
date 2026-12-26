"""Typed application settings with safe defaults."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from pathlib import Path


def default_data_dir() -> Path:
    """Per-user data directory (history database lives here)."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home())
        return Path(base) / "VYRON"
    return Path.home() / ".local" / "share" / "vyron"


@dataclass
class Settings:
    data_dir: Path = None  # type: ignore[assignment]
    history_enabled: bool = True
    # Free-tier model IDs (Alpha 0.3 defaults, checked Dec 2026).
    # Override in .env if a provider retires a model; never hard-code
    # model IDs in planner code.
    gemini_model: str = "gemini-3.5-flash-lite"
    groq_model: str = "openai/gpt-oss-20b"
    nvidia_model: str = "meta/llama-3.3-70b-instruct"
    # Provider order for the brain: comma-separated, e.g. "gemini,groq".
    brain_providers: str = "groq,nvidia,gemini"
    brain_timeout_seconds: float = 20.0
    # Push-to-talk voice (Alpha 0.8): Groq Whisper model, spoken
    # replies on/off by default, and the recording auto-stop limit.
    stt_model: str = "whisper-large-v3"
    tts_enabled: bool = True
    # Spoken-reply engine (Alpha 0.13.1): "edge" = neural hi-IN/
    # en-IN voices (online, reply text sent to Microsoft, no key),
    # "sapi" = fully offline Windows voices. Edge falls back to
    # SAPI automatically when offline.
    tts_engine: str = "edge"
    voice_max_seconds: float = 30.0
    # Local wake word (Alpha 0.11): off by default for privacy; the
    # user turns it on in the UI, or deliberately sets
    # VYRON_WAKE_WORD=1 to start listening on launch.
    wake_word_enabled: bool = False
    # Silence after speech that ends a voice command by itself.
    voice_silence_seconds: float = 1.4

    def __post_init__(self) -> None:
        if self.data_dir is None:
            self.data_dir = default_data_dir()
        self.data_dir = Path(self.data_dir)

    @property
    def database_path(self) -> Path:
        return self.data_dir / "vyron.db"

    @classmethod
    def from_env(cls, load_env_file: bool = True) -> "Settings":
        if load_env_file:
            from vyron.config.dotenv import load_dotenv

            load_dotenv()
        data_dir = os.environ.get("VYRON_DATA_DIR")
        defaults = cls()
        try:
            timeout = float(os.environ.get("VYRON_BRAIN_TIMEOUT_SECONDS", ""))
        except ValueError:
            timeout = defaults.brain_timeout_seconds
        if not math.isfinite(timeout):
            # 'inf'/'nan' in .env would break socket timeouts.
            timeout = defaults.brain_timeout_seconds
        try:
            voice_max = float(os.environ.get("VYRON_VOICE_MAX_SECONDS", ""))
        except ValueError:
            voice_max = defaults.voice_max_seconds
        if not math.isfinite(voice_max):
            voice_max = defaults.voice_max_seconds
        try:
            silence = float(
                os.environ.get("VYRON_VOICE_SILENCE_SECONDS", "")
            )
        except ValueError:
            silence = defaults.voice_silence_seconds
        if not math.isfinite(silence):
            silence = defaults.voice_silence_seconds
        return cls(
            data_dir=Path(data_dir) if data_dir else default_data_dir(),
            history_enabled=os.environ.get("VYRON_HISTORY", "1") != "0",
            gemini_model=os.environ.get("VYRON_GEMINI_MODEL", "").strip()
            or defaults.gemini_model,
            groq_model=os.environ.get("VYRON_GROQ_MODEL", "").strip()
            or defaults.groq_model,
            nvidia_model=(
                os.environ.get("NVIDIA_MODEL", "").strip()
                or os.environ.get("VYRON_NVIDIA_MODEL", "").strip()
                or defaults.nvidia_model
            ),
            brain_providers=os.environ.get("VYRON_BRAIN_PROVIDERS", "").strip()
            or defaults.brain_providers,
            brain_timeout_seconds=min(120.0, max(1.0, timeout)),
            stt_model=os.environ.get("VYRON_STT_MODEL", "").strip()
            or defaults.stt_model,
            tts_enabled=os.environ.get("VYRON_TTS", "1") != "0",
            tts_engine=(
                os.environ.get("VYRON_TTS_ENGINE", "").strip().lower()
                if os.environ.get("VYRON_TTS_ENGINE", "").strip().lower()
                in ("edge", "sapi") else defaults.tts_engine
            ),
            voice_max_seconds=min(60.0, max(5.0, voice_max)),
            wake_word_enabled=os.environ.get("VYRON_WAKE_WORD", "0") == "1",
            voice_silence_seconds=min(5.0, max(0.5, silence)),
        )
