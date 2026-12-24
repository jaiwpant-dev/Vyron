"""Text-to-speech via built-in Windows voices (Alpha 0.8).

Implementation choice: PowerShell + ``System.Speech`` (the SAPI
voices already installed with Windows) instead of pyttsx3. It needs
no extra dependency, works fully offline, and stopping speech is
simply terminating the child process - reliable STOP semantics with
no COM threading quirks in the UI process. Piper local voices remain
a later upgrade for better Hindi pronunciation.

Injection safety: the spoken text is passed on the child's standard
input and read by a fixed script. User or model text never appears
in the command line or the script, so quotes, ``$()``, backticks, or
semicolons in a reply cannot execute anything.

Only a short summary is spoken (see :func:`spoken_summary`): the
headline, plus the reply body when it is short. Long help/status
text stays on screen. Speech failure is silent-by-design at this
layer (``speak`` returns False); the reply is always visible in the
Response panel, so nothing is lost.
"""

from __future__ import annotations

import re
import subprocess
import sys
from typing import Callable, Optional, Protocol

# Fixed script: reads the text to speak from stdin. The text itself
# is data on a pipe, never part of this script or the command line.
_POWERSHELL_SCRIPT = (
    "$text = [Console]::In.ReadToEnd(); "
    "if ($text) { "
    "Add-Type -AssemblyName System.Speech; "
    "$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
    "try { $synth.Speak($text) } finally { $synth.Dispose() } "
    "}"
)

_MAX_SPOKEN_CHARS = 220
_SHORT_BODY_CHARS = 160


def build_speech_command(powershell: str = "powershell.exe") -> list[str]:
    """Argv for the speech child process (contains no user text)."""
    return [
        powershell,
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        _POWERSHELL_SCRIPT,
    ]


def spoken_summary(headline: str, body: str = "") -> str:
    """Short text worth speaking for a finished task.

    The headline always; the body only when it is a short single
    paragraph (for example "Started Calculator." or a refusal
    reason). Long help/status dumps become "Details are on screen."
    """
    headline = " ".join((headline or "").split()).strip()
    body = (body or "").strip()
    if not body:
        return headline
    single_line = " ".join(body.split())
    if len(single_line) <= _SHORT_BODY_CHARS and "\n" not in body:
        if single_line.lower().startswith(headline.lower().rstrip(".")):
            text = single_line
        elif headline:
            separator = " " if headline.endswith((".", "!", "?")) else ". "
            text = f"{headline}{separator}{single_line}"
        else:
            text = single_line
    else:
        text = f"{headline}. Details are on screen." if headline else ""
    if len(text) > _MAX_SPOKEN_CHARS:
        cut = text[:_MAX_SPOKEN_CHARS]
        boundary = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        text = cut[: boundary + 1] if boundary > 40 else cut.rstrip() + "…"
    return re.sub(r"\s+", " ", text).strip()


class TextToSpeech(Protocol):
    def speak(self, text: str) -> bool:
        """Start speaking without blocking. False if unavailable."""
        ...

    def stop(self) -> None:
        """Immediately halt speech (STOP semantics)."""
        ...


class WindowsSpeechTTS:
    """Offline speech through the built-in Windows SAPI voices."""

    def __init__(
        self,
        popen_factory: Callable = subprocess.Popen,
        platform: str = sys.platform,
        powershell: str = "powershell.exe",
    ) -> None:
        self._popen = popen_factory
        self._platform = platform
        self._powershell = powershell
        self._process: Optional[subprocess.Popen] = None

    @property
    def available(self) -> bool:
        return self._platform == "win32"

    @property
    def is_speaking(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def speak(self, text: str) -> bool:
        text = " ".join((text or "").split()).strip()
        if not text or not self.available:
            return False
        self.stop()  # A new reply replaces any speech in progress.
        kwargs: dict = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if self._platform == "win32":
            # No console window flashing on the user's desktop.
            kwargs["creationflags"] = getattr(
                subprocess, "CREATE_NO_WINDOW", 0
            )
        try:
            process = self._popen(
                build_speech_command(self._powershell), **kwargs
            )
        except OSError:
            return False
        self._process = process
        try:
            # Text travels on stdin only - never in argv or script.
            process.stdin.write(text.encode("utf-8"))
            process.stdin.close()
        except (OSError, ValueError):
            self.stop()
            return False
        return True

    def stop(self) -> None:
        process, self._process = self._process, None
        if process is not None and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass
