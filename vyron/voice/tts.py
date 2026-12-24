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

Only a short summary is spoken (see :func:`spoken_summary`): at
most two short sentences. Long help/status/list text is never read
aloud; it stays on screen. Speech also has a hard time cap, so a
stuck synthesiser process is terminated instead of talking (or
hanging) forever. Speech failure is silent-by-design at this
layer (``speak`` returns False); the reply is always visible in the
Response panel, so nothing is lost.
"""

from __future__ import annotations

import re
import subprocess
import sys
import threading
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

# Hard caps (Alpha 0.11): a spoken reply is at most two sentences
# and about ten seconds of speech. Earlier summaries could run to
# four lines, which felt like VYRON was stuck talking.
_MAX_SPOKEN_CHARS = 150
_SHORT_BODY_CHARS = 110
_MAX_SPEECH_SECONDS = 25.0
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def build_speech_command(powershell: str = "powershell.exe") -> list[str]:
    """Argv for the speech child process (contains no user text)."""
    return [
        powershell,
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        _POWERSHELL_SCRIPT,
    ]


def _first_sentences(text: str, limit: int) -> str:
    parts = [part.strip() for part in _SENTENCE_END.split(text) if part.strip()]
    return " ".join(parts[:limit])


def spoken_summary(headline: str, body: str = "") -> str:
    """Short text worth speaking for a finished task (max 2 sentences).

    The headline always; then the first sentence of the body when it
    is short. Long or multi-paragraph help/status/list text becomes
    "Details are on screen." and is never read aloud.
    """
    headline = _first_sentences(" ".join((headline or "").split()).strip(), 1)
    body = (body or "").strip()
    if not body:
        text = headline
    else:
        single_line = " ".join(body.split())
        first = _first_sentences(single_line, 1)
        if len(single_line) <= _SHORT_BODY_CHARS and "\n" not in body:
            if first.lower().startswith(headline.lower().rstrip(".")):
                text = first
            elif headline:
                separator = " " if headline.endswith((".", "!", "?")) else ". "
                text = f"{headline}{separator}{first}"
            else:
                text = first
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
        max_seconds: float = _MAX_SPEECH_SECONDS,
        timer_factory: Callable = threading.Timer,
        write_timeout: float = 2.0,
    ) -> None:
        self._popen = popen_factory
        self._platform = platform
        self._powershell = powershell
        self._max_seconds = max(1.0, float(max_seconds))
        self._timer_factory = timer_factory
        self._write_timeout = max(0.05, float(write_timeout))
        self._process: Optional[subprocess.Popen] = None
        self._kill_timer = None

    @property
    def available(self) -> bool:
        return self._platform == "win32"

    @property
    def is_speaking(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def speak(self, text: str) -> bool:
        # Hard length cap at this layer too: no caller can make
        # VYRON read a long document aloud.
        text = " ".join((text or "").split()).strip()[:_MAX_SPOKEN_CHARS]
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
        # Watchdog first (Alpha 0.11.1): the kill timer starts
        # before anything can block, so even a child that hangs
        # reading stdin is terminated instead of hanging speech.
        try:
            timer = self._timer_factory(self._max_seconds, self.stop)
            timer.daemon = True
            self._kill_timer = timer
            timer.start()
        except Exception:
            self._kill_timer = None
        # Text travels on stdin only - never in argv or script.
        # The write runs on a daemon thread with a hard timeout:
        # a synthesiser that never reads stdin must not block the
        # announce worker (and with it, later replies) forever.
        write_error: list[Exception] = []

        def write_text() -> None:
            try:
                process.stdin.write(text.encode("utf-8"))
                process.stdin.close()
            except (OSError, ValueError) as exc:
                write_error.append(exc)

        writer = threading.Thread(
            target=write_text, name="vyron-tts-write", daemon=True
        )
        writer.start()
        writer.join(self._write_timeout)
        if writer.is_alive() or write_error:
            self.stop()  # terminates the hung child, unblocking it
            return False
        return True

    def stop(self) -> None:
        timer, self._kill_timer = self._kill_timer, None
        if timer is not None:
            try:
                timer.cancel()
            except Exception:
                pass
        process, self._process = self._process, None
        if process is not None and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass
