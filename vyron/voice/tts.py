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

import os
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
    "try { "
    "if ($env:VYRON_TTS_VOICE) { "
    "try { $synth.SelectVoice($env:VYRON_TTS_VOICE) } catch {} }; "
    "$synth.Rate = 1; $synth.Volume = 100; "
    "$synth.Speak($text) } finally { $synth.Dispose() } "
    "}"
)
# Lists installed voices as "name|culture" lines (Alpha 0.12 voice
# selection + pre-warm: loading System.Speech once here makes the
# first real reply start faster).
_LIST_VOICES_SCRIPT = (
    "Add-Type -AssemblyName System.Speech; "
    "$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
    "try { foreach ($v in $synth.GetInstalledVoices()) { "
    "$i = $v.VoiceInfo; Write-Output ($i.Name + '|' + $i.Culture.Name) "
    "} } finally { $synth.Dispose() }"
)

# Preferred voices, best first: natural/neural and Indian-English /
# Hindi voices sound far less robotic than the legacy defaults.
_PREFERRED_VOICE_HINTS = (
    "natural", "neural", "aria", "jenny", "neerja", "prabhat",
    "heera", "ravi", "kalpana", "hemant", "zira", "david",
)


def choose_voice(voices):
    """Pick the best installed voice from [(name, culture), ...].

    Hindi / Indian-English first (the user's commands mix Hindi and
    English), then natural-sounding names, then any English voice.
    Returns the voice name or None to keep the Windows default.
    """
    cleaned = [(str(n).strip(), str(c).strip()) for n, c in voices
               if str(n).strip()]
    if not cleaned:
        return None

    def score(item):
        name, culture = item
        low = name.lower()
        points = 0
        if culture.lower().startswith("hi"):
            points += 50
        elif culture.lower() == "en-in":
            points += 45
        elif culture.lower().startswith("en"):
            points += 20
        for rank, hint in enumerate(_PREFERRED_VOICE_HINTS):
            if hint in low:
                points += 30 - rank
                break
        return points

    best = max(cleaned, key=score)
    return best[0] if score(best) > 0 else None


_HINGLISH_WORDS = {
    "karo", "kar", "kholo", "khol", "batao", "bata", "hai", "ho",
    "haan", "nahi", "kya", "mera", "meri", "mujhe", "boliye",
    "sun", "ruko", "band", "chalao", "dhoondo", "kitni", "kitna",
    "kaise", "theek", "shukriya", "namaste", "bhai", "yaar",
}


def detect_language(text):
    """'hi' for Hindi/Hinglish text, else 'en' (ack matching)."""
    text = text or ""
    if any("\u0900" <= ch <= "\u097f" for ch in text):
        return "hi"
    words = set(re.findall(r"[a-z]+", text.lower()))
    return "hi" if words & _HINGLISH_WORDS else "en"


_ACKS = {
    "en": ("Yes, I'm listening.", "Yes?", "Go ahead."),
    "hi": ("Haan, sun raha hoon.", "Boliye.", "Ji, boliye."),
}
_COMPLETION_ACKS = {"en": "Done.", "hi": "Ho gaya."}


def wake_ack(language="en", index=0):
    """Short rotating wake acknowledgement in the user's language."""
    options = _ACKS.get(language, _ACKS["en"])
    return options[index % len(options)]


def completion_ack(language="en"):
    return _COMPLETION_ACKS.get(language, _COMPLETION_ACKS["en"])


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


_VERSION_RE = re.compile(
    r"\b\d+\.\d+(?:\.\d+)?(?:-alpha|-beta)?\b|\balpha\b|\bbeta\b",
    re.IGNORECASE,
)
_METADATA_PREFIX_RE = re.compile(
    r"^(done|ho gaya|done — checked|done - checked)[.!—-]\s*",
    re.IGNORECASE,
)


def strip_spoken_metadata(text: str) -> str:
    """Remove version/status metadata that must never be spoken.

    Alpha 0.13.1: a greeting misrouted to the status tool made TTS
    read "VYRON 0.13.0-alpha is standby" aloud ("alpha alpha").
    Version numbers and alpha/beta tags stay on screen only.
    """
    cleaned = _VERSION_RE.sub("", text or "")
    cleaned = cleaned.replace("()", "").replace("( )", "")
    cleaned = re.sub(r"\s+([.,!?])", r"\1", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" -")
    return cleaned


def spoken_chat_reply(reply: str) -> str:
    """Exact text spoken for conversation: the reply, nothing else.

    No "Done", no headline, no version/status metadata - only the
    reply itself, capped like other spoken replies.
    """
    text = " ".join((reply or "").split()).strip()
    text = _METADATA_PREFIX_RE.sub("", text)
    text = strip_spoken_metadata(text)
    if len(text) > _MAX_SPOKEN_CHARS:
        text = _first_sentences(text, 2)
    if len(text) > _MAX_SPOKEN_CHARS:
        cut = text[:_MAX_SPOKEN_CHARS]
        boundary = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        text = cut[: boundary + 1] if boundary > 40 else cut.rstrip() + "…"
    # Long typed answer: speak only the gist, point to screen.
    if len(reply or "") > 600 and "screen par" not in text:
        text = text.rstrip("…") + " Poora jawab screen par hai."
    return text.strip()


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
    return strip_spoken_metadata(re.sub(r"\s+", " ", text).strip())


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
        self.voice_name: Optional[str] = None
        self._warmed = False
        self._warm_lock = threading.Lock()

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
        env = dict(os.environ)
        if self.voice_name:
            env["VYRON_TTS_VOICE"] = self.voice_name
        kwargs: dict = {
            "env": env,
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

    def warm_up(self) -> None:
        """Pre-load speech + pick the best voice, in background.

        Alpha 0.12: the first PowerShell/System.Speech start is
        the slow one; doing it when wake listening turns on makes
        the wake acknowledgement start almost immediately.
        """
        if not self.available:
            return
        with self._warm_lock:
            if self._warmed:
                return
            self._warmed = True

        def run() -> None:
            try:
                kwargs: dict = {
                    "stdin": subprocess.DEVNULL,
                    "stdout": subprocess.PIPE,
                    "stderr": subprocess.DEVNULL,
                    "timeout": 15,
                }
                if self._platform == "win32":
                    kwargs["creationflags"] = getattr(
                        subprocess, "CREATE_NO_WINDOW", 0
                    )
                result = subprocess.run(
                    [self._powershell, "-NoProfile",
                     "-NonInteractive", "-Command",
                     _LIST_VOICES_SCRIPT],
                    **kwargs,
                )
                voices = []
                for line in result.stdout.decode(
                    "utf-8", "replace"
                ).splitlines():
                    if "|" in line:
                        name, culture = line.split("|", 1)
                        voices.append((name, culture))
                chosen = choose_voice(voices)
                if chosen:
                    self.voice_name = chosen
            except Exception:
                pass  # default voice still works

        threading.Thread(
            target=run, name="vyron-tts-warm", daemon=True
        ).start()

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
