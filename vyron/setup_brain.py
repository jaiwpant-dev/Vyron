"""Foolproof brain key setup: ``python -m vyron.setup_brain``.

Manual .env editing turned out to be too fragile (wrong file, missing
``KEY=`` prefix, Notepad saving ``.env.txt``...). This helper asks for
the key once and writes the correct line itself:

- Prompts with hidden input (getpass) where available; the key is
  never echoed, logged, or printed back.
- Writes/updates ``.env`` in the project root, preserving unrelated
  lines and removing duplicate, alias, or bare-key lines for the same
  provider so exactly one ``GEMINI_API_KEY=...`` line remains.

``python -m vyron.setup_brain --check`` prints diagnostics that are
safe to paste anywhere: which candidate files exist and whether each
provider key is present (length only, never the value).
"""

from __future__ import annotations

import argparse
import getpass
import os
import re
import sys
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence

from vyron.config.dotenv import (
    KEY_ALIASES,
    candidate_env_files,
    is_placeholder,
    load_dotenv,
    normalize_secret,
    project_root,
    read_env_file,
)
from vyron.config.secrets import get_raw_secret, get_secret

_BARE_KEY_LINE = re.compile(
    r"^(?:AIza[0-9A-Za-z_\-]{20,}|AQ\.[0-9A-Za-z_\-]{10,}|gsk_[0-9A-Za-z]{20,})$"
)

# Typical key lengths, used only for human-readable diagnostics.
_EXPECTED_LENGTH = {"GEMINI_API_KEY": 39, "GROQ_API_KEY": 44}
_KEY_SOURCE = {
    "GEMINI_API_KEY": "AI Studio",
    "GROQ_API_KEY": "the Groq console",
}


def clean_key(raw: str) -> str:
    """Strip whitespace/quotes a paste may have carried along."""
    return raw.strip().strip('"').strip("'").strip()


def validate_key(raw: str, canonical: str = "GEMINI_API_KEY") -> str:
    """Return the usable key or raise ValueError with a safe message.

    A paste containing surrounding text or the same key repeated is
    reduced to the first recognisable key token. Anything else that
    is not a plausible key (20-100 chars, key charset) is refused and
    nothing is written - this stops a several-hundred-character
    repeated paste from being saved as if it were a key.
    """
    cleaned = clean_key(raw)
    if not cleaned:
        raise ValueError("No key was entered; nothing was written.")
    if is_placeholder(cleaned):
        raise ValueError(
            "That looks like the placeholder text, not a real key; "
            "nothing was written."
        )
    key = normalize_secret(canonical, cleaned)
    if key is None:
        expected = _EXPECTED_LENGTH.get(canonical, 39)
        source = _KEY_SOURCE.get(canonical, "the provider console")
        raise ValueError(
            "That does not look like a valid API key "
            f"(received {len(cleaned)} characters; expected about "
            f"{expected}). Nothing was written. Copy only the key "
            f"from {source} and try again."
        )
    return key


def _is_provider_line(line: str, canonical: str) -> bool:
    """True for lines that set this provider's key in any accepted form."""
    stripped = line.strip().lstrip("\ufeff").strip()
    if not stripped or stripped.startswith("#"):
        return False
    if stripped.lower().startswith("export "):
        stripped = stripped[len("export ") :].lstrip()
    if "=" in stripped:
        name = stripped.partition("=")[0].strip().upper()
        return name in KEY_ALIASES[canonical]
    token = clean_key(stripped)
    if not _BARE_KEY_LINE.match(token):
        return False
    # Bare keys: AIza.../AQ.... is Gemini, gsk_... is Groq.
    is_gemini = token.startswith(("AIza", "AQ."))
    return is_gemini == (canonical == "GEMINI_API_KEY")


def write_key(
    raw_key: str, root: Optional[Path] = None, canonical: str = "GEMINI_API_KEY"
) -> Path:
    """Write ``canonical=<key>`` into ``<root>/.env``; return its path.

    Unrelated lines are preserved. Existing lines for the same
    provider (canonical, alias, or bare pasted key) are removed so
    the new key is the only one that can be picked up.
    """
    key = validate_key(raw_key, canonical)
    root = project_root() if root is None else Path(root)
    env_path = root / ".env"
    kept: list[str] = []
    try:
        existing = env_path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        existing = ""
    for line in existing.splitlines():
        if _is_provider_line(line, canonical):
            continue
        kept.append(line.rstrip("\r"))
    while kept and not kept[-1].strip():
        kept.pop()
    kept.append(f"{canonical}={key}")
    tmp_path = root / ".env.tmp"
    tmp_path.write_text("\n".join(kept) + "\n", encoding="utf-8")
    os.replace(tmp_path, env_path)
    return env_path


def check_report(
    root: Optional[Path] = None,
    cwd: Optional[Path] = None,
    environ: Optional[Mapping[str, str]] = None,
) -> str:
    """Diagnostics safe to share: presence and lengths, never values."""
    root = project_root() if root is None else Path(root)
    cwd = Path.cwd() if cwd is None else Path(cwd)
    lines = ["VYRON brain setup check (no key values shown):"]
    candidates = candidate_env_files(cwd=cwd, root=root)
    for path in candidates:
        values = read_env_file(path)
        if values is None:
            lines.append(f"- {path}: not found")
        else:
            found = ", ".join(sorted(values)) or "no keys recognised"
            lines.append(f"- {path}: found ({found})")
    # Effective configuration: environment plus merged candidate files.
    effective: dict[str, str] = dict(os.environ if environ is None else environ)
    load_dotenv(candidates, environ=effective)
    configured = False
    for canonical, label in (
        ("GEMINI_API_KEY", "Gemini"),
        ("GROQ_API_KEY", "Groq"),
    ):
        raw = get_raw_secret(canonical, effective)
        secret = get_secret(canonical, effective)
        if raw is None:
            lines.append(f"- {label} key: not present")
        elif secret is not None and raw == secret:
            configured = True
            lines.append(f"- {label} key: present (length {len(secret)})")
        elif secret is not None:
            # Recoverable (e.g. the key pasted repeatedly): the brain
            # can use the extracted key, but the stored value should
            # be cleaned up by re-running setup.
            configured = True
            expected = _EXPECTED_LENGTH.get(canonical, 39)
            lines.append(
                f"- {label} key: present but looks wrong "
                f"(length {len(raw)}, expected about {expected}); "
                "a valid-looking key was recovered from it - re-run "
                "python -m vyron.setup_brain to clean it up"
            )
        else:
            expected = _EXPECTED_LENGTH.get(canonical, 39)
            lines.append(
                f"- {label} key: present but looks wrong "
                f"(length {len(raw)}, expected about {expected}); "
                "re-run python -m vyron.setup_brain and paste only "
                "the key"
            )
    lines.append(
        "- Brain configured: "
        + ("yes" if configured else "no - run: python -m vyron.setup_brain")
    )
    return "\n".join(lines)


def _default_prompt() -> str:
    try:
        return getpass.getpass("Paste your Gemini API key and press Enter: ")
    except (EOFError, KeyboardInterrupt):
        raise
    except Exception:
        # Some terminals cannot hide input; fall back to visible input.
        return input("Paste your Gemini API key and press Enter: ")


def main(
    argv: Optional[Sequence[str]] = None,
    prompt_fn: Optional[Callable[[], str]] = None,
    root: Optional[Path] = None,
    out: Callable[[str], None] = print,
) -> int:
    parser = argparse.ArgumentParser(
        prog="vyron.setup_brain",
        description="Set up the free Gemini API key for the VYRON brain.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Print setup diagnostics without showing any key values.",
    )
    args = parser.parse_args(argv)
    root = project_root() if root is None else Path(root)

    if args.check:
        out(check_report(root=root))
        return 0

    env_path = root / ".env"
    out("VYRON brain setup")
    out(f"Your key will be saved to: {env_path}")
    out("It stays on this computer only - never share it in chat or GitHub.")
    out("Get a free key at: https://aistudio.google.com/apikey")
    try:
        raw = (prompt_fn or _default_prompt)()
    except (EOFError, KeyboardInterrupt):
        out("Cancelled; nothing was written.")
        return 2
    try:
        written = write_key(raw, root=root)
    except ValueError as exc:
        out(str(exc))
        return 2
    out(f"Saved. Brain key written to {written} (value not shown).")
    out("Next steps:")
    out("1. Close VYRON if it is running, then start it again (Fn+F5).")
    out("2. Type 'status' - it should report the Gemini brain.")
    out("3. Try: mujhe kuch likhna hai")
    return 0


if __name__ == "__main__":
    sys.exit(main())
