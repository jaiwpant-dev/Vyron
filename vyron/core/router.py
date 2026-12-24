"""Deterministic command router.

Known commands are handled locally: fast, offline, predictable, and free.
The router understands natural English and Hinglish phrasing for the
supported commands, including wake/filler words ("vyron", "bhai",
"please", "zara", ...). Anything it cannot resolve unambiguously is
refused honestly; the brain planner handles free-form phrasing behind
the same plan contract.

Supported phrasing (after filler words are stripped):
- Help:   "help", "madad", "commands", "menu", "what can you do",
          "kya kar sakte ho"
- Status: "status", "status batao", "stithi", "kya haal hai"
- Open app: a bare app name or app name with an open verb, for the
          allowlisted apps (calculator, notepad, chrome, edge, vscode,
          explorer, settings, paint, task manager). "browser" opens
          Chrome (the primary browser).
- Open folder: downloads / documents / desktop / pictures / music /
          videos / home, e.g. "downloads kholo", "mera documents folder".
- System info: "time kya hai", "kitne baje hain", "battery kitni hai",
          "system info", "date kya hai".
Only allowlisted app/folder IDs can ever be opened.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

# Spoken phrase -> (tool_name, argument_name, argument_value, description)
_TARGET_PHRASES: dict[tuple[str, ...], tuple[str, str, str, str]] = {}


def _app(phrase: str, app_id: str, display: str) -> None:
    _TARGET_PHRASES[tuple(phrase.split())] = (
        "open_app",
        "app_id",
        app_id,
        f"Open {display}",
    )


def _folder(phrase: str, folder_id: str, display: str) -> None:
    _TARGET_PHRASES[tuple(phrase.split())] = (
        "open_folder",
        "folder_id",
        folder_id,
        f"Open {display} folder",
    )


_app("calculator", "calculator", "Calculator")
_app("calc", "calculator", "Calculator")
_app("notepad", "notepad", "Notepad")
_app("chrome", "chrome", "Google Chrome")
_app("google chrome", "chrome", "Google Chrome")
_app("browser", "chrome", "Google Chrome")
_app("edge", "edge", "Microsoft Edge")
_app("microsoft edge", "edge", "Microsoft Edge")
_app("vscode", "vscode", "Visual Studio Code")
_app("vs code", "vscode", "Visual Studio Code")
_app("visual studio code", "vscode", "Visual Studio Code")
_app("code editor", "vscode", "Visual Studio Code")
_app("explorer", "explorer", "File Explorer")
_app("file explorer", "explorer", "File Explorer")
_app("computer", "explorer", "File Explorer")  # "my computer" ("my" is filler)
_app("settings", "settings", "Settings")
_app("paint", "paint", "Paint")
_app("ms paint", "paint", "Paint")
_app("task manager", "task_manager", "Task Manager")

_folder("downloads", "downloads", "Downloads")
_folder("download", "downloads", "Downloads")
_folder("documents", "documents", "Documents")
_folder("document", "documents", "Documents")
_folder("desktop", "desktop", "Desktop")
_folder("pictures", "pictures", "Pictures")
_folder("photos", "pictures", "Pictures")
_folder("music", "music", "Music")
_folder("songs", "music", "Music")
_folder("videos", "videos", "Videos")
_folder("home", "home", "Home")

_OPEN_VERBS = {"open", "launch", "start", "run", "kholo", "khol", "chalao", "chala"}

# Wake words, politeness and Hinglish filler that carry no command meaning.
# Note: "mein" is deliberately NOT filler, so "calculator mein 2+2 karo"
# stays unmatched and is refused instead of guessed.
_FILLER = {
    "please", "the", "a", "an", "app", "application",
    "karo", "kar", "do", "de",
    "vyron", "hey", "bhai", "yaar", "zara", "jara", "na", "toh", "to",
    "me", "mujhe", "mera", "meri", "my", "folder",
}

_HINGLISH_MARKERS = {
    "kholo", "khol", "chalao", "chala", "madad", "stithi", "batao",
    "kya", "haal", "sakte", "bhai", "yaar", "zara", "jara", "mujhe",
    "kitni", "kitna", "baje", "samay", "mera", "meri",
}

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

# Spoken phrase -> system_info topic. Matched after filler removal, so
# "battery kitni hai batao" keeps "batao" and is listed explicitly.
_SYSTEM_INFO_PHRASES: dict[tuple[str, ...], str] = {
    ("time",): "time",
    ("time", "kya", "hai"): "time",
    ("time", "batao"): "time",
    ("abhi", "time"): "time",
    ("kitne", "baje", "hain"): "time",
    ("kitne", "baje"): "time",
    ("samay",): "time",
    ("samay", "batao"): "time",
    ("samay", "kya", "hai"): "time",
    ("what", "time", "is", "it"): "time",
    ("date",): "time",
    ("date", "kya", "hai"): "time",
    ("aaj", "ki", "date"): "time",
    ("aaj", "date", "kya", "hai"): "time",
    ("battery",): "battery",
    ("battery", "kitni", "hai"): "battery",
    ("battery", "kitni"): "battery",
    ("battery", "batao"): "battery",
    ("battery", "percentage"): "battery",
    ("charge", "kitna", "hai"): "battery",
    ("system", "info"): "all",
    ("system", "information"): "all",
    ("system", "details"): "all",
    ("pc", "info"): "all",
    ("laptop", "info"): "all",
}

_REFUSAL = (
    "I cannot do that yet. In this version I understand: 'help' "
    "(or 'madad'), 'status' (or 'status batao'), opening apps such as "
    "'chrome kholo', 'calculator' or 'vscode kholo', opening folders "
    "such as 'downloads kholo' or 'mera documents folder', and system "
    "information such as 'time kya hai' or 'battery kitni hai'."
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
    if content in _SYSTEM_INFO_PHRASES:
        topic = _SYSTEM_INFO_PHRASES[content]
        return RouteResult(
            matched=True,
            intent="system_info",
            tool_name="system_info",
            arguments={"topic": topic},
            description="Report system information",
            language=language,
        )

    # Bare target name, or target name with an open verb; nothing else may
    # remain, so ambiguous requests (two targets, or target + unrelated
    # content) refuse instead of guessing.
    rest = tuple(w for w in content if w not in _OPEN_VERBS)
    target = _TARGET_PHRASES.get(rest)
    if target is not None:
        tool_name, arg_name, value, description = target
        return RouteResult(
            matched=True,
            intent=tool_name,
            tool_name=tool_name,
            arguments={arg_name: value},
            description=description,
            language=language,
        )

    return RouteResult(matched=False, language=language, refusal=_REFUSAL)
