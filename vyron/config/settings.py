"""Typed application settings with safe defaults."""

from __future__ import annotations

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
    # Provider order for the brain: comma-separated, e.g. "gemini,groq".
    brain_providers: str = "gemini,groq"
    brain_timeout_seconds: float = 20.0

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
        return cls(
            data_dir=Path(data_dir) if data_dir else default_data_dir(),
            history_enabled=os.environ.get("VYRON_HISTORY", "1") != "0",
            gemini_model=os.environ.get("VYRON_GEMINI_MODEL", "").strip()
            or defaults.gemini_model,
            groq_model=os.environ.get("VYRON_GROQ_MODEL", "").strip()
            or defaults.groq_model,
            brain_providers=os.environ.get("VYRON_BRAIN_PROVIDERS", "").strip()
            or defaults.brain_providers,
            brain_timeout_seconds=max(1.0, timeout),
        )
