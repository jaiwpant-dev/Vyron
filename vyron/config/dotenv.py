"""Robust .env loader (no third-party dependency).

Real-world .env files are messy, especially on Windows: Notepad adds a
BOM and CRLF line endings, saves ``.env.txt`` instead of ``.env``, and
people paste a bare API key with no ``KEY=`` prefix. This loader
tolerates all of that so key setup cannot silently fail:

- UTF-8 BOM, CRLF, blank lines and ``#`` comments.
- Spaces around ``=``, quoted values, lowercase key names and an
  optional ``export `` prefix.
- Key aliases: ``GOOGLE_API_KEY`` / ``GEMINI_KEY`` count as
  ``GEMINI_API_KEY``; ``GROQ_KEY`` counts as ``GROQ_API_KEY``.
- A bare key line (no ``=``) that looks like a Gemini key (``AIza...``)
  or a Groq key (``gsk_...``) is accepted as that provider's key.
- Several candidate files are merged: the first value found for a key
  wins, but scanning continues so a key missing from one file can
  still be found in a later one. Placeholder values never block a
  real key in a later file.

Values are never printed. The files themselves are gitignored; only
``.env.example`` with placeholders is committed.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Iterable, MutableMapping, Optional

# Canonical environment variable -> accepted aliases (canonical first).
KEY_ALIASES: dict[str, tuple[str, ...]] = {
    "GEMINI_API_KEY": ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GEMINI_KEY"),
    "GROQ_API_KEY": ("GROQ_API_KEY", "GROQ_KEY"),
}

_ALIAS_TO_CANONICAL = {
    alias: canonical
    for canonical, aliases in KEY_ALIASES.items()
    for alias in aliases
}

# Bare pasted keys: Gemini keys start with "AIza", Groq keys with "gsk_".
_BARE_KEY_PATTERNS = (
    ("GEMINI_API_KEY", re.compile(r"^AIza[0-9A-Za-z_\-]{26,}$")),
    ("GROQ_API_KEY", re.compile(r"^gsk_[0-9A-Za-z_\-]{20,}$")),
)

_PLACEHOLDER_PREFIXES = ("your-", "paste-", "<")


def is_placeholder(value: str) -> bool:
    """True for untouched .env.example placeholders / empty values."""
    cleaned = value.strip().strip('"').strip("'").strip()
    return not cleaned or cleaned.lower().startswith(_PLACEHOLDER_PREFIXES)


def project_root() -> Path:
    """Repository root (the folder containing the ``vyron`` package)."""
    return Path(__file__).resolve().parents[2]


def candidate_env_files(
    cwd: Optional[Path] = None, root: Optional[Path] = None
) -> list[Path]:
    """Where a .env may live, in priority order.

    Working directory first, then project root; ``.env.txt`` variants
    last because Windows Notepad often appends ``.txt``.
    """
    cwd = Path.cwd() if cwd is None else Path(cwd)
    root = project_root() if root is None else Path(root)
    seen: set[Path] = set()
    candidates: list[Path] = []
    for path in (
        cwd / ".env",
        root / ".env",
        cwd / ".env.txt",
        root / ".env.txt",
    ):
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            candidates.append(path)
    return candidates


def canonical_key(name: str) -> str:
    """Map a (possibly lowercase / alias) key name to its canonical form."""
    upper = name.strip().upper()
    return _ALIAS_TO_CANONICAL.get(upper, upper)


def _clean_value(value: str) -> str:
    return value.strip().strip('"').strip("'").strip()


def parse_env_text(text: str) -> dict[str, str]:
    """Parse .env content into canonical KEY -> value (first wins).

    Placeholder and empty values are skipped so they cannot shadow a
    real key later in the same file or in another file.
    """
    values: dict[str, str] = {}
    # utf-8-sig decoding upstream removes a BOM; strip one here too so
    # text passed directly is equally safe.
    for raw_line in text.lstrip("\ufeff").splitlines():
        line = raw_line.strip().strip("\ufeff").strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("export "):
            line = line[len("export ") :].lstrip()
        if "=" in line:
            key, _, value = line.partition("=")
            key = canonical_key(key)
            value = _clean_value(value)
            if key and not is_placeholder(value) and key not in values:
                values[key] = value
            continue
        # Bare pasted key with no KEY= prefix.
        token = _clean_value(line)
        if " " in token or "\t" in token:
            continue
        for canonical, pattern in _BARE_KEY_PATTERNS:
            if pattern.match(token) and canonical not in values:
                values[canonical] = token
                break
    return values


def read_env_file(path: Path) -> Optional[dict[str, str]]:
    """Parse one candidate file; None if it cannot be read."""
    try:
        text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None
    return parse_env_text(text)


def load_dotenv(
    paths: Optional[Iterable[Path]] = None,
    environ: Optional[MutableMapping[str, str]] = None,
) -> list[Path]:
    """Merge all readable candidate files into ``environ``.

    Existing environment variables are never overridden. The first
    value found for a key wins; later files still contribute keys the
    earlier ones lacked. Returns the files actually read.
    """
    env: MutableMapping[str, str] = os.environ if environ is None else environ
    loaded: list[Path] = []
    for path in paths if paths is not None else candidate_env_files():
        values = read_env_file(Path(path))
        if values is None:
            continue
        loaded.append(Path(path))
        for key, value in values.items():
            if key not in env or is_placeholder(env.get(key, "")):
                env[key] = value
    return loaded
