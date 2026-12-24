"""Deterministic command router.

Known commands are handled locally: fast, offline, predictable, and free.
The router understands natural English and Hinglish phrasing for the
supported commands, including wake/filler words ("vyron", "bhai",
"please", "zara", ...). Anything it cannot resolve unambiguously is
refused honestly; in Alpha 0.3 an LLM planner will handle free-form
phrasing behind the same plan contract.

Supported phrasing (after filler words are stripped):
- Help:   "help", "help me", "madad", "madad karo", "commands", "menu",
          "what can you do", "kya kar sakte ho"
- Status: "status", "system status", "status batao", "stithi",
          "kya haal hai"
- Open:   a bare app name ("calculator", "calc", "notepad") or an app
          name with an open verb ("open the calculator please",
          "vyron calculator kholo", "calculator open karo bhai",
          "notepad chalao na", "calc khol do")
Only allowlisted app IDs (calculator, notepad) can ever be opened.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

# Supported applications and the words users may use for them.
_APP_ALIASES = {
    "calculator": "calculator",
    "calc": "calculator",
    "notepad": "notepad",
}

_OPEN_VERBS = {"open", "launch", "start", "run", "kholo", "khol", "chalao", "chala"}

# Wake words, politeness and Hinglish filler that carry no command meaning.
# Note: "mein" is deliberately NOT filler, so "calculator mein 2+2 karo"
# stays unmatched and is refused instead of guessed.
_FILLER = {
    "please", "the", "a", "an", "app", "application",
    "karo", "kar", "do", "de",
    "vyron", "hey", "bhai", "yaar", "zara", "jara", "na", "toh", "to",
    "me", "mujhe",
}

_HINGLISH_MARKERS = {
    "kholo", "khol", "chalao", "chala", "madad", "stithi", "batao",
    "kya", "haal", "sakte", "bhai", "yaar", "zara", "jara", "mujhe",
}

# Phrases are matched after filler removal, so "madad karo" -> ["madad"]
# and "kya kar sakte ho" -> ["kya", "sakte", "ho"].
_HELP_PHRASES = {
    ("help",),
    ("madad",),
    ("commands",),
    ("menu",),
    ("what", "can", "you"),  # "what can you do" ("do" is filler)
    ("kya", "sakte", "ho"),
    ("kya", "kya", "sakte", "ho"),
    ("tum", "kya", "sakte", "ho"),
}

_STATUS_PHRASES = {
    ("status",),
    ("system", "status"),
    ("status", "batao"),
    ("stithi",),
    ("kya", "haal", "hai"),
    ("haal", "batao"),
}

_REFUSAL = (
    "I cannot do that yet. In this version I understand: 'help' "
    "(or 'madad' / 'what can you do'), 'status' (or 'status batao'), "
    "'open calculator' and 'open notepad'. Hinglish works too, for "
    "example 'calculator kholo' or 'notepad chalao', and a bare app "
    "name such as 'calculator' opens it directly."
)


@dataclass(frozen=True)
class RouteResult:
    """Outcome of routing one command."""

    matched: bool
    intent: str = ""
    tool_name: str = ""
    arguments: dict[str, Any] = field(default_factory=dict)
    description: str = ""
    language: str = "en"
    refusal: str = ""


def _normalise(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def route(text: str) -> RouteResult:
    """Route a text command to a registered tool, or refuse honestly."""
    words = _normalise(text)
    if not words:
        return RouteResult(
            matched=False,
            refusal="I did not receive a command. Try 'help' to see what I can do.",
        )

    language = "hi-Latn" if any(w in _HINGLISH_MARKERS for w in words) else "en"
    content = tuple(w for w in words if w not in _FILLER)

    if content in _HELP_PHRASES:
        return RouteResult(
            matched=True,
            intent="help",
            tool_name="help",
            description="Show available commands",
            language=language,
        )
    if content in _STATUS_PHRASES:
        return RouteResult(
            matched=True,
            intent="status",
            tool_name="status",
            description="Report VYRON status",
            language=language,
        )

    # Bare app name, or app name with an open verb; nothing else may remain,
    # so ambiguous requests (two apps, or app + unrelated content) refuse.
    apps = [_APP_ALIASES[w] for w in content if w in _APP_ALIASES]
    rest = [w for w in content if w not in _OPEN_VERBS and w not in _APP_ALIASES]
    if len(apps) == 1 and not rest:
        app_id = apps[0]
        return RouteResult(
            matched=True,
            intent="open_app",
            tool_name="open_app",
            arguments={"app_id": app_id},
            description=f"Open {app_id}",
            language=language,
        )

    return RouteResult(matched=False, language=language, refusal=_REFUSAL)
