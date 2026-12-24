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
    # Model IDs for later phases are pinned here after evaluation,
    # never hard-coded in planner code. Empty = not configured yet.
    gemini_model: str = ""
    groq_model: str = ""

    def __post_init__(self) -> None:
        if self.data_dir is None:
            self.data_dir = default_data_dir()
        self.data_dir = Path(self.data_dir)

    @property
    def database_path(self) -> Path:
        return self.data_dir / "vyron.db"

    @classmethod
    def from_env(cls) -> "Settings":
        data_dir = os.environ.get("VYRON_DATA_DIR")
        return cls(
            data_dir=Path(data_dir) if data_dir else default_data_dir(),
            history_enabled=os.environ.get("VYRON_HISTORY", "1") != "0",
            gemini_model=os.environ.get("VYRON_GEMINI_MODEL", ""),
            groq_model=os.environ.get("VYRON_GROQ_MODEL", ""),
        )
