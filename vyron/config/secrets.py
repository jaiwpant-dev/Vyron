"""Secret loading for later phases (free-tier API keys).

Keys come from environment variables only. They are never written to
source, logs, the database, or the UI, and never printed. Alpha 0.2 needs
no keys at all.
"""

from __future__ import annotations

import os
from typing import Optional

_KNOWN_KEYS = ("GEMINI_API_KEY", "GROQ_API_KEY")


def get_secret(name: str) -> Optional[str]:
    if name not in _KNOWN_KEYS:
        raise ValueError(f"Unknown secret name: {name}")
    value = os.environ.get(name, "").strip()
    return value or None


def has_secret(name: str) -> bool:
    return get_secret(name) is not None
