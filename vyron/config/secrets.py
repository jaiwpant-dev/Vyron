"""Secret loading for the free-tier brain API keys (Alpha 0.3).

Keys come from environment variables or the local .env file only. They
are never written to source, logs, the database, or the UI, and never
printed. VYRON runs fine with no keys: built-in commands still work and
free-form requests explain that the brain is not configured.
"""

from __future__ import annotations

import os
from typing import Optional

_KNOWN_KEYS = ("GEMINI_API_KEY", "GROQ_API_KEY")


def get_secret(name: str) -> Optional[str]:
    if name not in _KNOWN_KEYS:
        raise ValueError(f"Unknown secret name: {name}")
    value = os.environ.get(name, "").strip()
    # Treat untouched .env.example placeholders as "not configured".
    if not value or value.startswith(("your-", "paste-", "<")):
        return None
    return value


def has_secret(name: str) -> bool:
    return get_secret(name) is not None
