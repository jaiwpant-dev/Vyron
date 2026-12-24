"""Secret loading for the free-tier brain API keys (Alpha 0.3).

Keys come from environment variables or the local .env file only. They
are never written to source, logs, the database, or the UI, and never
printed. VYRON runs fine with no keys: built-in commands still work and
free-form requests explain that the brain is not configured.

Aliases are accepted (``GOOGLE_API_KEY`` / ``GEMINI_KEY`` for Gemini,
``GROQ_KEY`` for Groq) and lookup is case-insensitive for the variable
name, matching the tolerant .env loader in ``vyron.config.dotenv``.
"""

from __future__ import annotations

import os
from typing import Mapping, Optional

from vyron.config.dotenv import (
    KEY_ALIASES,
    clean_secret_value,
    is_placeholder,
    normalize_secret,
)

_KNOWN_KEYS = tuple(KEY_ALIASES)


def _raw_values(
    name: str, environ: Optional[Mapping[str, str]]
) -> list[str]:
    if name not in _KNOWN_KEYS:
        raise ValueError(f"Unknown secret name: {name}")
    env: Mapping[str, str] = os.environ if environ is None else environ
    # Exact canonical/alias names first, then any case variation.
    lowered = {key.lower(): value for key, value in env.items()}
    values: list[str] = []
    for alias in KEY_ALIASES[name]:
        raw = env.get(alias)
        if raw is None:
            raw = lowered.get(alias.lower(), "")
        value = clean_secret_value(raw)
        if not is_placeholder(value):
            values.append(value)
    return values


def get_raw_secret(
    name: str, environ: Optional[Mapping[str, str]] = None
) -> Optional[str]:
    """First non-placeholder raw value, even if it looks bogus.

    Diagnostics use this to report a present-but-wrong key (for
    example a 529-character repeated paste) without showing it.
    """
    values = _raw_values(name, environ)
    return values[0] if values else None


def get_secret(
    name: str, environ: Optional[Mapping[str, str]] = None
) -> Optional[str]:
    """First usable key for a provider, or None.

    Values are normalised (see ``normalize_secret``): a repeated or
    debris-carrying paste is reduced to the real key, while an
    unrecoverable blob counts as not configured rather than being
    sent to the provider.
    """
    for value in _raw_values(name, environ):
        normalized = normalize_secret(name, value)
        if normalized is not None:
            return normalized
    return None


def has_secret(
    name: str, environ: Optional[Mapping[str, str]] = None
) -> bool:
    return get_secret(name, environ) is not None
