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
    "NVIDIA_API_KEY": ("NVIDIA_API_KEY", "NVIDIA_KEY"),
}

_ALIAS_TO_CANONICAL = {
    alias: canonical
    for canonical, aliases in KEY_ALIASES.items()
    for alias in aliases
}

# Bare pasted keys: Gemini keys start with "AIza" (or the newer "AQ."),
# Groq keys with "gsk_".
_BARE_KEY_PATTERNS = (
    ("GEMINI_API_KEY", re.compile(r"^(?:AIza[0-9A-Za-z_\-]{20,}|AQ\.[0-9A-Za-z_\-]{10,})$")),
    ("GROQ_API_KEY", re.compile(r"^gsk_[0-9A-Za-z]{20,}$")),
    ("NVIDIA_API_KEY", re.compile(r"^nvapi-[0-9A-Za-z_\-]{20,}$")),
)

# Recognisable key tokens inside a larger paste. The setup helper uses
# these to recover the one real key when a paste contains surrounding
# text or the same key repeated several times.
_KEY_TOKEN_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "GEMINI_API_KEY": (
        re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
        re.compile(r"AQ\.[0-9A-Za-z_\-]{10,}"),
    ),
    "GROQ_API_KEY": (re.compile(r"gsk_[0-9A-Za-z]{20,}"),),
    "NVIDIA_API_KEY": (re.compile(r"nvapi-[0-9A-Za-z_\-]{20,}"),),
}

_KEY_CHARSET = re.compile(r"^[A-Za-z0-9._-]+$")
_MIN_KEY_LENGTH = 20
_MAX_KEY_LENGTH = 200

_PLACEHOLDER_PREFIXES = ("your-", "paste-", "<")


def is_placeholder(value: str) -> bool:
    """True for untouched .env.example placeholders / empty values."""
    cleaned = value.strip().strip('"').strip("'").strip()
    return not cleaned or cleaned.lower().startswith(_PLACEHOLDER_PREFIXES)


def project_root() -> Path:
    """Repository root (the folder containing the ``vyron`` package)."""
    return Path(__file__).resolve().parents[2]


def safe_cwd() -> Path:
    """Current directory, or the project root if it no longer exists.

    A deleted working directory makes Path.cwd() raise; key setup and
    startup must degrade to the project folder instead of crashing.
    """
    try:
        return Path.cwd()
    except OSError:
        return project_root()


def candidate_env_files(
    cwd: Optional[Path] = None, root: Optional[Path] = None
) -> list[Path]:
    """Where a .env may live, in priority order.

    Working directory first, then project root; ``.env.txt`` variants
    last because Windows Notepad often appends ``.txt``.
    """
    cwd = safe_cwd() if cwd is None else Path(cwd)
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


def clean_secret_value(value: str) -> str:
    """Strip whitespace/quotes a paste may have carried along."""
    return _clean_value(value)


def _is_plausible_key(value: str) -> bool:
    return (
        _MIN_KEY_LENGTH <= len(value) <= _MAX_KEY_LENGTH
        and _KEY_CHARSET.match(value) is not None
    )


def _repeated_unit(segment: str) -> Optional[str]:
    """Return the unit if ``segment`` is one key pasted repeatedly.

    A concatenated repeat (``KEYKEYKEY...``) is a single run of key
    characters, so a plain token regex would swallow all of it. The
    smallest period that regenerates the whole segment is the key.
    """
    for size in range(_MIN_KEY_LENGTH, _MAX_KEY_LENGTH + 1):
        unit = segment[:size]
        repeats = (len(segment) + size - 1) // size
        if (unit * repeats)[: len(segment)] == segment:
            return unit
    return None


def extract_key_token(canonical: str, text: str) -> Optional[str]:
    """Extract the first recognisable key token from a larger paste."""
    for pattern in _KEY_TOKEN_PATTERNS.get(canonical, ()):
        for match in pattern.finditer(text):
            token = match.group(0)
            if len(token) <= _MAX_KEY_LENGTH:
                if _is_plausible_key(token):
                    return token
                continue
            unit = _repeated_unit(token)
            if unit is not None and _is_plausible_key(unit):
                return unit
    return None


def normalize_secret(canonical: str, value: str) -> Optional[str]:
    """Return a usable key from a raw value, or None if it is bogus.

    A clean key (20-100 chars, key charset) is returned as-is. A paste
    containing surrounding text or the same key repeated is reduced to
    the first recognisable token. Anything else - notably the
    529-character blob produced by pasting repeatedly into the setup
    prompt with no recoverable token - is rejected so it can never be
    treated as a configured brain.
    """
    cleaned = clean_secret_value(value)
    if is_placeholder(cleaned):
        return None
    token = extract_key_token(canonical, cleaned)
    if token is not None and token != cleaned:
        # Prefer the extracted token when the paste as a whole is not
        # itself a plausible key, or when the token has a typical key
        # length and the rest is surrounding paste debris.
        if not _is_plausible_key(cleaned) or len(token) <= 60:
            return token
    if _is_plausible_key(cleaned):
        return cleaned
    return token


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
