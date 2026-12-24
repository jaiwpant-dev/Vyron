"""Deterministic command router.

Known commands are handled locally: fast, offline, predictable, and free.
The router understands English plus basic Hinglish phrasing for the
supported commands. Anything it cannot resolve is refused honestly; in
Alpha 0.3 an LLM planner will handle free-form phrasing behind the same
plan contract.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

# Supported applications and the words users may use for them.
_APP_ALIASES = {
    "calculator": "calculator",
    "calc": "calculator",
    "notepad": "notepad",
}

_OPEN_VERBS = {"open", "launch", "start", "run", "kholo", "khol", "chalao", "chala"}
_FILLER = {"please", "the", "a", "an", "app", "application", "karo", "kar", "do", "de"}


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

    hinglish = any(w in _OPEN_VERBS - {"open", "launch", "start", "run"} for w in words)
    language = "hi-Latn" if hinglish else "en"
    content = [w for w in words if w not in _FILLER]

    if content in (["help"], ["madad"]):
        return RouteResult(
            matched=True,
            intent="help",
            tool_name="help",
            description="Show available commands",
            language=language,
        )
    if content in (["status"], ["stithi"]):
        return RouteResult(
            matched=True,
            intent="status",
            tool_name="status",
            description="Report VYRON status",
            language=language,
        )

    # "open calculator", "calculator kholo", "notepad chalao", ...
    verbs = [w for w in content if w in _OPEN_VERBS]
    apps = [_APP_ALIASES[w] for w in content if w in _APP_ALIASES]
    rest = [w for w in content if w not in _OPEN_VERBS and w not in _APP_ALIASES]
    if len(apps) == 1 and verbs and not rest:
        app_id = apps[0]
        return RouteResult(
            matched=True,
            intent="open_app",
            tool_name="open_app",
            arguments={"app_id": app_id},
            description=f"Open {app_id}",
            language=language,
        )

    return RouteResult(
        matched=False,
        language=language,
        refusal=(
            "I cannot do that yet. In this version I understand: 'help', "
            "'status', 'open calculator', and 'open notepad' "
            "(Hinglish works too, for example 'calculator kholo')."
        ),
    )
