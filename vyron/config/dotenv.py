"""Minimal .env loader (no third-party dependency).

Reads ``KEY=value`` lines from a ``.env`` file into the process
environment without overriding variables that are already set. Values
are never printed. The file itself is gitignored; only ``.env.example``
with placeholders is committed.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, Optional


def candidate_env_files() -> list[Path]:
    """Where a .env may live: working directory, then project root."""
    seen: list[Path] = []
    for path in (Path.cwd() / ".env", Path(__file__).resolve().parents[2] / ".env"):
        if path not in seen:
            seen.append(path)
    return seen


def load_dotenv(paths: Optional[Iterable[Path]] = None) -> list[Path]:
    """Load the first existing .env file. Returns files actually read."""
    loaded: list[Path] = []
    for path in paths if paths is not None else candidate_env_files():
        try:
            lines = Path(path).read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            if stripped.startswith("export "):
                stripped = stripped[len("export "):].lstrip()
            key, _, value = stripped.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
        loaded.append(Path(path))
        break  # first existing file wins
    return loaded
