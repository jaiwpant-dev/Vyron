"""Foolproof brain key setup: ``python -m vyron.setup_brain``.

Manual .env editing turned out to be too fragile (wrong file, missing
``KEY=`` prefix, Notepad saving ``.env.txt``...). This helper asks for
the key once and writes the correct line itself:

- Prompts with hidden input (getpass) where available; the key is
  never echoed, logged, or printed back.
- Writes/updates ``.env`` in the project root, preserving unrelated
  lines and removing duplicate, alias, or bare-key lines for the same
  provider so exactly one key line remains. By default it sets up the
Gemini key; ``--groq`` sets up a Groq key instead (same hidden-input
flow, writes ``GROQ_API_KEY=...`` and preserves any Gemini line).

``python -m vyron.setup_brain --check`` prints diagnostics that are
safe to paste anywhere: which candidate files exist and whether each
provider key is present (length only, never the value).

``python -m vyron.setup_brain --test`` goes one step further: it makes
one real planning call (nothing is executed) and prints a safe report
that can be pasted anywhere for diagnosis.
"""

from __future__ import annotations

import argparse
import getpass
import math
import os
import re
import sys
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence

from vyron.config.dotenv import (
    KEY_ALIASES,
    safe_cwd,
    candidate_env_files,
    is_placeholder,
    load_dotenv,
    normalize_secret,
    project_root,
    read_env_file,
)
from vyron.config.secrets import get_raw_secret, get_secret
from vyron.config.settings import Settings

_BARE_KEY_LINE = re.compile(
    r"^(?:AIza[0-9A-Za-z_\-]{20,}|AQ\.[0-9A-Za-z_\-]{10,}|gsk_[0-9A-Za-z]{20,}|nvapi-[0-9A-Za-z_\-]{20,})$"
)

# Typical key lengths, used only for human-readable diagnostics.
_EXPECTED_LENGTH = {"GEMINI_API_KEY": 39, "GROQ_API_KEY": 44, "NVIDIA_API_KEY": 70}
_KEY_SOURCE = {
    "GEMINI_API_KEY": "AI Studio",
    "GROQ_API_KEY": "the Groq console",
    "NVIDIA_API_KEY": "build.nvidia.com",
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
    if canonical == "NVIDIA_API_KEY" and key is not None and not key.startswith("nvapi-"):
        key = None
    if canonical == "GROQ_API_KEY" and key is not None and not key.startswith("gsk_"):
        # Groq keys always start with gsk_; a plausible-looking string
        # without that prefix is some other credential pasted by
        # mistake, and saving it would only fail later at call time.
        key = None
    if key is None:
        expected = _EXPECTED_LENGTH.get(canonical, 39)
        source = _KEY_SOURCE.get(canonical, "the provider console")
        hint = (
            " Groq keys start with 'gsk_'."
            if canonical == "GROQ_API_KEY"
            else " NVIDIA keys start with 'nvapi-'."
            if canonical == "NVIDIA_API_KEY" else ""
        )
        raise ValueError(
            "That does not look like a valid API key "
            f"(received {len(cleaned)} characters; expected about "
            f"{expected}).{hint} Nothing was written. Copy only the key "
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
    # Bare keys identify their provider by prefix.
    if token.startswith(("AIza", "AQ.")):
        return canonical == "GEMINI_API_KEY"
    if token.startswith("gsk_"):
        return canonical == "GROQ_API_KEY"
    if token.startswith("nvapi-"):
        return canonical == "NVIDIA_API_KEY"
    return False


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
    cwd = safe_cwd() if cwd is None else Path(cwd)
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
        ("GROQ_API_KEY", "Groq"),
        ("NVIDIA_API_KEY", "NVIDIA"),
        ("GEMINI_API_KEY", "Gemini"),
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


TEST_COMMAND = "mujhe kuch likhna hai"

_KEY_LIKE = re.compile(
    r"(?:AIza[0-9A-Za-z_\-]{10,}|AQ\.[0-9A-Za-z_\-]{10,}"
    r"|gsk_[0-9A-Za-z]{10,}|nvapi-[0-9A-Za-z_\-]{10,}|Bearer\s+\S+)"
)


def sanitize_diagnostic(text: str, limit: int = 300) -> str:
    """Make provider error text safe to paste anywhere.

    Key-like tokens are stripped and the result truncated; provider
    messages should never contain keys, but diagnostics must be safe
    even if one ever does.
    """
    cleaned = _KEY_LIKE.sub("[redacted]", str(text))
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > limit:
        cleaned = cleaned[: limit - 1].rstrip() + "…"
    return cleaned


def _settings_from(environ: Mapping[str, str]) -> Settings:
    defaults = Settings()
    try:
        timeout = float(environ.get("VYRON_BRAIN_TIMEOUT_SECONDS", ""))
    except ValueError:
        timeout = defaults.brain_timeout_seconds
    if not math.isfinite(timeout):
        timeout = defaults.brain_timeout_seconds
    return Settings(
        gemini_model=environ.get("VYRON_GEMINI_MODEL", "").strip()
        or defaults.gemini_model,
        groq_model=environ.get("VYRON_GROQ_MODEL", "").strip()
        or defaults.groq_model,
        nvidia_model=(
            environ.get("NVIDIA_MODEL", "").strip()
            or environ.get("VYRON_NVIDIA_MODEL", "").strip()
            or defaults.nvidia_model
        ),
        brain_providers=environ.get("VYRON_BRAIN_PROVIDERS", "").strip()
        or defaults.brain_providers,
        brain_timeout_seconds=min(120.0, max(1.0, timeout)),
    )


def _build_test_providers(settings: Settings, environ: Mapping[str, str]):
    """Configured providers in order, mirroring vyron.main.build_providers."""
    from vyron.brain.providers import GeminiProvider, GroqProvider, NvidiaProvider

    available = {}
    gemini_key = get_secret("GEMINI_API_KEY", environ)
    if gemini_key:
        available["gemini"] = GeminiProvider(
            gemini_key,
            settings.gemini_model,
            timeout_seconds=settings.brain_timeout_seconds,
        )
    groq_key = get_secret("GROQ_API_KEY", environ)
    if groq_key:
        available["groq"] = GroqProvider(
            groq_key,
            settings.groq_model,
            timeout_seconds=settings.brain_timeout_seconds,
        )
    nvidia_key = get_secret("NVIDIA_API_KEY", environ)
    if nvidia_key:
        available["nvidia"] = NvidiaProvider(
            nvidia_key,
            settings.nvidia_model,
            timeout_seconds=settings.brain_timeout_seconds,
        )
    providers = []
    for name in settings.brain_providers.split(","):
        provider = available.pop(name.strip().lower(), None)
        if provider is not None:
            providers.append(provider)
    providers.extend(available.values())
    return providers


def self_test_report(
    root: Optional[Path] = None,
    cwd: Optional[Path] = None,
    environ: Optional[Mapping[str, str]] = None,
    providers: Optional[Sequence] = None,
) -> tuple[str, int]:
    """One real planning call; safe report + exit code. Executes nothing."""
    from vyron.brain.planner import BrainPlanner
    from vyron.core.planner import Plan
    from vyron.tools.builtin import build_default_registry

    root = project_root() if root is None else Path(root)
    cwd = safe_cwd() if cwd is None else Path(cwd)
    effective: dict[str, str] = dict(os.environ if environ is None else environ)
    load_dotenv(candidate_env_files(cwd=cwd, root=root), environ=effective)
    settings = _settings_from(effective)
    if providers is None:
        providers = _build_test_providers(settings, effective)

    lines = ["VYRON brain self-test (no key values shown):"]
    for canonical, label, model in (
        ("GROQ_API_KEY", "Groq", settings.groq_model),
        ("NVIDIA_API_KEY", "NVIDIA", settings.nvidia_model),
        ("GEMINI_API_KEY", "Gemini", settings.gemini_model),
    ):
        secret = get_secret(canonical, effective)
        if secret:
            lines.append(f"- {label} key: present (length {len(secret)}), model {model}")
        else:
            lines.append(f"- {label} key: not present, model {model}")
    order = ", ".join(p.name for p in providers) or "none"
    lines.append(f"- Provider order: {order}")
    lines.append(f"- Brain configured: {'yes' if providers else 'no'}")
    if not providers:
        lines.append(
            "- Result: FAILED - no usable API key. "
            "Run: python -m vyron.setup_brain"
        )
        return "\n".join(lines), 1

    lines.append(f'- Test command (planning only, nothing executed): "{TEST_COMMAND}"')
    registry = build_default_registry()
    for index, provider in enumerate(providers):
        planner = BrainPlanner(registry, [provider])
        result = planner.plan(TEST_COMMAND)
        if isinstance(result, Plan) and result.steps:
            steps = "; ".join(
                f"{step.tool_name}({step.arguments})" for step in result.steps
            )
            lines.append(
                f"- {provider.name} ({provider.model}): SUCCESS - planned {steps}"
            )
            lines.append("- Result: OK - the brain can plan free-form requests.")
            return "\n".join(lines), 0
        if planner.last_failures:
            failure = planner.last_failures[0]
            status = (
                f"HTTP {failure['status']}, " if failure.get("status") else ""
            )
            detail = sanitize_diagnostic(failure.get("detail") or "")
            lines.append(
                f"- {provider.name} ({provider.model}): FAILED - "
                f"{status}category: {failure['kind']}"
                + (f", provider said: {detail}" if detail else "")
            )
        else:
            reason = sanitize_diagnostic(getattr(result, "reason", ""))
            lines.append(
                f"- {provider.name} ({provider.model}): FAILED - "
                f"model refused/unusable plan: {reason}"
            )
        if index + 1 < len(providers):
            lines.append("- Trying fallback provider...")
    if len(providers) == 1:
        lines.append(
            "- No fallback provider configured (add a free NVIDIA key "
            "with --nvidia or a Groq key with --groq for fallback)."
        )
    lines.append("- Result: FAILED - see provider error above.")
    return "\n".join(lines), 1


def _default_prompt(label: str = "Gemini") -> str:
    try:
        return getpass.getpass(f"Paste your {label} API key and press Enter: ")
    except (EOFError, KeyboardInterrupt):
        raise
    except Exception:
        # Some terminals cannot hide input; fall back to visible input.
        return input(f"Paste your {label} API key and press Enter: ")


def main(
    argv: Optional[Sequence[str]] = None,
    prompt_fn: Optional[Callable[[], str]] = None,
    root: Optional[Path] = None,
    out: Callable[[str], None] = print,
) -> int:
    parser = argparse.ArgumentParser(
        prog="vyron.setup_brain",
        description=(
            "Set up a free API key for the VYRON brain "
            "(Gemini by default, Groq with --groq, NVIDIA with --nvidia)."
        ),
    )
    parser.add_argument(
        "--groq",
        action="store_true",
        help=(
            "Set up a free Groq API key instead of Gemini. Writes "
            "GROQ_API_KEY to .env, preserving any Gemini key."
        ),
    )
    parser.add_argument(
        "--nvidia",
        action="store_true",
        help=(
            "Set up a free NVIDIA Build API key. Writes "
            "NVIDIA_API_KEY to .env, preserving other keys. "
            "NVIDIA becomes the second brain after Groq."
        ),
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Print setup diagnostics without showing any key values.",
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help=(
            "Make one real brain planning call (nothing is executed) "
            "and print a safe diagnostic report."
        ),
    )
    args = parser.parse_args(argv)
    root = project_root() if root is None else Path(root)

    if args.check:
        out(check_report(root=root))
        return 0

    if args.test:
        report, code = self_test_report(root=root)
        out(report)
        return code

    if args.nvidia:
        canonical, label = "NVIDIA_API_KEY", "NVIDIA"
        key_url = "https://build.nvidia.com"
    elif args.groq:
        canonical, label = "GROQ_API_KEY", "Groq"
        key_url = "https://console.groq.com/keys"
    else:
        canonical, label = "GEMINI_API_KEY", "Gemini"
        key_url = "https://aistudio.google.com/apikey"
    env_path = root / ".env"
    out(f"VYRON brain setup ({label})")
    out(f"Your key will be saved to: {env_path}")
    out("It stays on this computer only - never share it in chat or GitHub.")
    out(f"Get a free key at: {key_url}")
    try:
        raw = prompt_fn() if prompt_fn is not None else _default_prompt(label)
    except (EOFError, KeyboardInterrupt):
        out("Cancelled; nothing was written.")
        return 2
    try:
        written = write_key(raw, root=root, canonical=canonical)
    except ValueError as exc:
        out(str(exc))
        return 2
    except OSError:
        out(
            "Could not write the .env file in the project folder. "
            "Check that the folder is writable (not read-only) and "
            "try again; nothing was saved."
        )
        return 2
    out(f"Saved. {label} brain key written to {written} (value not shown).")
    out("Next steps:")
    out(
        "1. Verify it works: "
        ".venv\\Scripts\\python.exe -m vyron.setup_brain --test"
    )
    out("2. Close VYRON if it is running, then start it again (Fn+F5).")
    out(f"3. Type 'status' - it should report the {label} brain.")
    out("4. Try: mujhe kuch likhna hai")
    return 0


if __name__ == "__main__":
    sys.exit(main())
